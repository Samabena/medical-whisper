"""Agent vocal **sandwich** (v3) — composition STT → agent + TTS (LIVE-7.2 / VOX-6).

Implémente le port `SpeechAgentPort` en **composant** trois briques derrière leurs ports :
- `SttStreamPort` : audio → transcripts (partiels stables, endpoint, finaux) ;
- `ReplyProvider` : tour utilisateur → réplique de l'agent **en streaming** ;
- `TtsPort` : réplique (découpée **par phrase** via le segmenteur) → audio.

Le sandwich expose exactement la même interface `SpeechSession` que l'ancien agent S2S :
l'orchestrateur (`RunLiveDialogue`) et tout son câblage latence (spéculatif, backchannel,
barge-in) fonctionnent **sans modification**. L'extraction du formulaire reste dans
l'orchestrateur (`FormExtractorPort`), nourrie par les transcripts utilisateur émis ici.

Mapping des événements émis vers l'orchestrateur :
- `SttPartial(stable)` → `Transcript(user, stable=True)`  (déclenchement spéculatif) ;
- `SttEndpoint`        → `SpeechEndpoint`                  (backchannel + spéculatif) ;
- `SttFinal`           → `Transcript(user, final)` puis la réplique agent (texte + audio).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Callable

from app.application.live.segmenter import aiter_sentences
from app.application.live.turn_end import hold_unfinished
from app.application.ports.llm import LlmUnavailableError
from app.application.ports.speech_agent import (
    LLM_UNAVAILABLE,
    AgentTurnEnd,
    AudioChunk,
    Backchannel,
    SpeechEndpoint,
    SpeechError,
    SpeechEvent,
    Transcript,
)
from app.application.ports.stt import SttEndpoint, SttFinal, SttPartial, SttSession, SttStreamPort
from app.application.ports.tts import TtsPort
from app.domain.value_objects import Language
from app.infrastructure.speech.reply import ReplyProvider

logger = logging.getLogger(__name__)

ReplyFactory = Callable[[str, Language], ReplyProvider]

# Symboles/markdown que le TTS prononcerait littéralement (« arobase », « dièse »…).
_EMOJI = re.compile(
    "[\U0001f000-\U0001faff\U00002600-\U000027bf\U0001f1e6-\U0001f1ff←-⇿⌀-⏿]"
)
_SYMBOLS = re.compile(r"[*_#`~|<>^=+@&{}\[\]\\/]+")


def clean_for_tts(text: str) -> str:
    """Nettoie une réplique avant synthèse vocale : retire émojis, markdown et symboles
    que Piper lirait à voix haute (@, #, *, …), normalise les espaces."""
    t = _EMOJI.sub("", text)
    t = re.sub(r"^\s*[-•]\s+", "", t, flags=re.M)  # puces de liste
    t = _SYMBOLS.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


@dataclass
class SandwichSpeechSession:
    """Session sandwich : pont STT ↔ (agent + TTS), exposé comme `SpeechSession`."""

    stt: SttSession
    tts: TtsPort
    reply: ReplyProvider
    voice: str
    language: Language
    clause_min_chars: int = 60  # segmentation fine (clauses) pour le 1er son ; 0 = phrases seules
    # VOX-22.3 — Amorces : si la réponse n'a pas encore de son après `filler_delay_ms`, l'agent
    # dit une courte amorce (« Je note. ») au lieu d'un silence. 0 ou liste vide = désactivé.
    fillers: tuple[str, ...] = ()
    filler_delay_ms: int = 0
    turn_hold_ms: int = 0  # VOX-22.2

    def __post_init__(self) -> None:
        self._out: asyncio.Queue[SpeechEvent | None] = asyncio.Queue()
        self._reply_lock = asyncio.Lock()
        self._closed = False
        self._phase = "collecte"  # « recap » = dialogue piloté par l'orchestrateur
        self._says: set[asyncio.Task] = set()  # répliques imposées (`say`) en cours
        self._filler_pcm: list[tuple[str, bytes]] = []  # amorces pré-synthétisées
        self._filler_next = 0
        self._warm: asyncio.Task | None = None
        self._spelling = False
        self._courant: asyncio.Task | None = None  # réplique en cours (VOX-22.1)
        self._abandon: asyncio.Task | None = None  # réplique interrompue volontairement
        if self.fillers and self.filler_delay_ms > 0:
            self._warm = asyncio.create_task(self._prepare_fillers())
        self._pump = asyncio.create_task(self._pump_stt())
        self._opening = asyncio.create_task(self._dire(self.reply.opening()))

    def _stt_events(self) -> AsyncIterator:
        """Événements STT, avec la fin de tour sémantique (VOX-22.2) : un final inachevé
        (« le patient a… euh ») attend `turn_hold_ms` une éventuelle suite avant de partir."""
        if self.turn_hold_ms <= 0:
            return self.stt.events()
        return hold_unfinished(
            self.stt.events(),
            hold_s=self.turn_hold_ms / 1000,
            language=self.language,
            active=lambda: not self._spelling,
        )

    async def _prepare_fillers(self) -> None:
        """Synthétise les amorces une fois, à l'ouverture : elles partent ensuite sans attendre."""
        for texte in self.fillers:
            try:
                pcm = b"".join([c async for c in self.tts.stream(texte, self.voice) if c])
            except Exception as exc:  # noqa: BLE001 — sans amorce, la session fonctionne
                logger.warning("Amorce %r non synthétisée : %r", texte, exc)
                continue
            if pcm:
                self._filler_pcm.append((texte, pcm))

    async def _amorce_si_silence(self, son: asyncio.Event) -> None:
        """Après `filler_delay_ms` sans premier son, joue la prochaine amorce (en rotation)."""
        try:
            await asyncio.wait_for(son.wait(), self.filler_delay_ms / 1000)
            return  # la réponse a parlé à temps
        except asyncio.TimeoutError:
            pass
        if self._closed or son.is_set() or not self._filler_pcm:
            return
        texte, pcm = self._filler_pcm[self._filler_next % len(self._filler_pcm)]
        self._filler_next += 1
        logger.debug("Amorce jouée après %d ms de réflexion : %r", self.filler_delay_ms, texte)
        await self._out.put(Backchannel(texte, audio=pcm))

    async def _dire(self, source: AsyncIterator[str], *, amorce: bool = False) -> None:
        """Synthétise une réplique agent **par phrase/clause**, en STREAMING (TTS pipeliné).

        Chaque phrase est synthétisée en flux : ses chunks PCM sont relayés au fil de l'eau
        (plusieurs `AudioChunk` par phrase) → premier son plus tôt et lecture gapless côté
        navigateur. La segmentation fine (clauses) réduit encore la latence du 1er son.
        `amorce` : réponse à un tour utilisateur, une amorce peut masquer la réflexion."""
        async with self._reply_lock:
            # Le délai court une fois la réplique précédente finie : pas d'amorce par-dessus.
            son = asyncio.Event()
            guet = (
                asyncio.create_task(self._amorce_si_silence(son))
                if amorce and self.fillers and self.filler_delay_ms > 0
                else None
            )
            courant = asyncio.create_task(self._dire_phrases(source, son))
            self._courant = courant
            try:
                await courant
            except asyncio.CancelledError:
                if self._abandon is not courant:
                    raise  # fermeture de la session, pas une interruption
                # Barge-in (VOX-22.1) : LLM et TTS arrêtés ; la fin de tour réactive l'audio
                # côté orchestrateur pour la réponse à ce que l'utilisateur vient de dire.
                logger.info("Réplique abandonnée : l'utilisateur a repris la parole")
                await self._out.put(AgentTurnEnd())
            finally:
                self._courant = None
                son.set()
                if guet is not None and not guet.done():
                    guet.cancel()

    async def interrupt(self) -> None:
        """Abandonne la réplique en cours (génération et synthèse), s'il y en a une."""
        courant = self._courant
        if courant is not None and not courant.done():
            self._abandon = courant
            courant.cancel()

    async def _dire_phrases(self, source: AsyncIterator[str], son: asyncio.Event) -> None:
        """Corps de `_dire`, appelé sous `_reply_lock`."""
        t0 = time.perf_counter()
        premier_son = True
        try:
            async for phrase in aiter_sentences(
                source, clause_min_chars=self.clause_min_chars
            ):
                if self._closed:
                    return
                parle = clean_for_tts(phrase)  # texte « parlable » (sans @, #, *, émojis…)
                if not parle:
                    continue  # phrase = uniquement des symboles : rien à dire
                await self._out.put(Transcript(parle, "agent", is_final=False))
                logger.debug(
                    "Agent : phrase prête à %d ms : %r", (time.perf_counter() - t0) * 1000, parle
                )
                try:
                    async for pcm in self.tts.stream(parle, self.voice):
                        if self._closed:
                            return
                        if pcm and premier_son:
                            premier_son = False
                            son.set()
                            logger.debug(
                                "Agent : 1er son (TTS) à %d ms", (time.perf_counter() - t0) * 1000
                            )
                        if pcm:
                            await self._out.put(AudioChunk(pcm))
                except Exception as exc:  # noqa: BLE001 — le TTS ne doit pas casser le relais
                    # %r expose le TYPE même quand str(exc) est vide (ex. NotImplementedError
                    # de create_subprocess_exec sous SelectorEventLoop : uvicorn --reload).
                    logger.warning("TTS en échec : %r", exc)
                    continue
        except LlmUnavailableError as exc:
            # GPU injoignable : on le signale (l'orchestrateur prévient l'utilisateur et
            # clôt la session) ; le relais STT/TTS reste vivant pour le message de secours.
            logger.warning("LLM indisponible : %s", exc)
            await self._out.put(SpeechError(str(exc), code=LLM_UNAVAILABLE))
            return
        await self._out.put(AgentTurnEnd())

    async def _pump_stt(self) -> None:
        try:
            async for ev in self._stt_events():
                if isinstance(ev, SttPartial):
                    if ev.stable and ev.text.strip():
                        await self._out.put(Transcript(ev.text, "user", stable=True))
                elif isinstance(ev, SttEndpoint):
                    await self._out.put(SpeechEndpoint())
                elif isinstance(ev, SttFinal):
                    if ev.text.strip():
                        await self._out.put(Transcript(ev.text, "user", is_final=True))
                        # Hors collecte (correction finale, récap), l'orchestrateur pilote
                        # le dialogue (récap/corrections/validation) : pas d'auto-réponse LLM.
                        if self._phase == "collecte":
                            await self._dire(self.reply.reply(ev.text), amorce=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            await self._out.put(SpeechError(str(exc)))
        finally:
            await self._out.put(None)

    # --- Interface SpeechSession --------------------------------------------
    async def send_audio(self, frame: bytes) -> None:
        await self.stt.send_audio(frame)

    async def end_user_turn(self) -> None:
        await self.stt.end_turn()

    # --- Capacités optionnelles (ContextAwareSession / SpeakDirectSession) ---
    async def update_context(self, context: str, *, phase: str) -> None:
        """Pousse l'état du formulaire au LLM et mémorise la phase du dialogue."""
        self._phase = phase
        setter = getattr(self.reply, "set_context", None)
        if setter is not None:
            setter(context)

    async def set_spelling_mode(self, on: bool, *, answering: bool = False) -> None:
        """Épellation (LIVE-17.3) : relaie la consigne « lettres seulement » au STT s'il la gère."""
        self._spelling = on  # pendant l'épellation, pas de retenue sémantique (VOX-22.2)
        setter = getattr(self.stt, "set_spelling_mode", None)
        if setter is not None:
            await setter(on, answering=answering)

    async def say(self, text: str) -> None:
        """Prononce un texte imposé (récapitulatif…) : transcript + TTS, hors LLM.

        Lancé en tâche de fond pour ne pas bloquer la boucle d'événements de
        l'orchestrateur pendant la synthèse ; `_reply_lock` (dans `_dire`) sérialise
        avec une éventuelle réplique LLM en cours."""

        async def _once() -> AsyncIterator[str]:
            yield text

        tache = asyncio.create_task(self._dire(_once()))
        self._says.add(tache)
        tache.add_done_callback(self._says.discard)

    async def events(self) -> AsyncIterator[SpeechEvent]:
        while True:
            ev = await self._out.get()
            if ev is None:
                return
            yield ev

    async def close(self) -> None:
        self._closed = True
        taches = [self._pump, self._opening, *self._says]
        if self._warm is not None:
            taches.append(self._warm)
        for tache in taches:
            if not tache.done():
                tache.cancel()
        await asyncio.gather(*taches, return_exceptions=True)
        await self.stt.close()
        await self._out.put(None)


@dataclass
class SandwichSpeechAgent:
    """Fabrique d'agents sandwich. Compose STT + TTS + fabrique de `ReplyProvider`."""

    stt_stream: SttStreamPort
    tts: TtsPort
    reply_factory: ReplyFactory
    hotwords: list[str] = field(default_factory=list)  # repli si la session n'en fournit pas
    clause_min_chars: int = 60  # segmentation fine (clauses) pour réduire la latence du 1er son
    fillers: tuple[str, ...] = ()  # VOX-22.3
    filler_delay_ms: int = 0
    turn_hold_ms: int = 0  # VOX-22.2

    async def open(
        self,
        *,
        persona: str,
        voice: str,
        language: Language,
        hotwords: list[str] | None = None,
    ) -> SandwichSpeechSession:
        # Hotwords du formulaire (par session) prioritaires ; sinon repli sur ceux de l'agent.
        mots = list(hotwords) if hotwords else self.hotwords
        stt = await self.stt_stream.open(language=language, hotwords=mots)
        reply = self.reply_factory(persona, language)
        return SandwichSpeechSession(
            stt=stt,
            tts=self.tts,
            reply=reply,
            voice=voice,
            language=language,
            clause_min_chars=self.clause_min_chars,
            fillers=self.fillers,
            filler_delay_ms=self.filler_delay_ms,
            turn_hold_ms=self.turn_hold_ms,
        )
