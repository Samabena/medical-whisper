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
from app.application.ports.tts import TTS_SAMPLE_RATE, TtsPort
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
    que Piper lirait à voix haute (@, #, *, …), normalise les espaces.

    Retire aussi les didascalies entre parenthèses ou crochets (« (interrompu par le
    médecin) », « [rire] ») : jamais prononcées. Une phrase sans aucune lettre (« … »)
    devient vide : rien à synthétiser."""
    t = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", " ", text)
    t = _EMOJI.sub("", t)
    t = re.sub(r"^\s*[-•]\s+", "", t, flags=re.M)  # puces de liste
    t = _SYMBOLS.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t if re.search(r"[^\W\d_]|\d", t) else ""


def _mots(text: str) -> list[str]:
    """Mots normalisés (minuscules, sans accents) pour comparer deux paroles."""
    import unicodedata

    t = unicodedata.normalize("NFD", text.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.findall(r"[a-z0-9]+", t)


ECHO_RATIO = 0.7  # au moins 70 % des mots repris à l'agent : écho, phrase ignorée
DOUBT_RATIO = 0.4  # au moins 40 % : voix mêlées, transcription douteuse


def agent_overlap(user_text: str, agent_words: set[str]) -> float:
    """Part des mots de la phrase « entendue » que l'agent vient lui-même de dire.

    Sans casque, le micro capte la voix de l'agent : le STT la transcrit comme si le
    médecin parlait. Une phrase d'un seul mot (« oui », « non ») vaut toujours 0.
    """
    # Mots outils exclus : « le patient a… » répondant à « quel âge a le patient ? »
    # partage « le », « a »… sans être un écho.
    mots = [m for m in _mots(user_text) if m not in _MOTS_OUTILS]
    if len(mots) < 2 or not agent_words:
        return 0.0
    return sum(1 for m in mots if m in agent_words) / len(mots)


_MOTS_OUTILS = frozenset(
    "le la les l un une des du de d a au aux et ou en est c ce ces cet cette il elle ils "
    "elles on je j vous nous tu me m te t se s sa son ses mon ma mes votre vos notre nos "
    "qui que qu quoi pour par sur dans avec pas ne n y the a an of to and is it you "
    "patient patiente".split()
)


def looks_like_echo(user_text: str, agent_words: set[str]) -> bool:
    """Vrai si la phrase « entendue » reprend surtout les mots que l'agent vient de dire."""
    return agent_overlap(user_text, agent_words) >= ECHO_RATIO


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
    # Garde anti-écho : une phrase finale arrivée pendant que l'agent est audible (ou dans
    # `echo_tail_s` après) et faite surtout de ses mots est ignorée. 0 = désactivé.
    echo_tail_s: float = 1.5

    def __post_init__(self) -> None:
        # Ce que l'agent a dit récemment : (mots, fin estimée de la lecture côté client).
        self._dit: list[list] = []  # [mots: set[str], fin: float, début: float]
        self._audible_until = 0.0  # fin estimée de la lecture de l'audio déjà envoyé
        # Fin de la dernière phrase captée (le transcript final peut arriver bien après).
        self._fin_parole: float | None = None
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
                # Mémorisée AVANT la synthèse : une phrase coupée par un barge-in peut
                # aussi revenir en écho. Sa fin est mise à jour au fil des chunks.
                debut_phrase = max(time.monotonic(), self._audible_until)
                dite: list = [set(_mots(parle)), debut_phrase, debut_phrase]
                self._dit.append(dite)
                logger.debug(
                    # Longueur seulement : au récap, l'agent relit les données du patient.
                    "Agent : phrase prête à %d ms (%d caractères)",
                    (time.perf_counter() - t0) * 1000, len(parle),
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
                            debut = max(time.monotonic(), self._audible_until)
                            self._audible_until = debut + len(pcm) / (2 * TTS_SAMPLE_RATE)
                            dite[1] = self._audible_until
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
                    self._fin_parole = time.monotonic()
                    await self._out.put(SpeechEndpoint())
                elif isinstance(ev, SttFinal):
                    tr = self._accueillir(ev)
                    if tr is not None:
                        await self._out.put(tr)
                        # Hors collecte (correction finale, récap), l'orchestrateur pilote
                        # le dialogue (récap/corrections/validation) : pas d'auto-réponse LLM.
                        if self._phase == "collecte":
                            await self._dire(self.reply.reply(tr.text), amorce=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            await self._out.put(SpeechError(str(exc)))
        finally:
            await self._out.put(None)

    def _accueillir(self, ev: SttFinal) -> Transcript | None:
        """Filtre une phrase finale du STT avant qu'elle n'atteigne l'agent et le formulaire.

        - sans aucune lettre ni chiffre (« ... », « [silence] ») : ignorée ;
        - faite surtout des mots que l'agent disait : écho, ignorée ;
        - en partie faite de ses mots, ou signalée par le STT (lexique récité) : gardée
          mais douteuse (valeurs « incertain »).

        Une phrase captée pendant que l'agent parle n'est PAS douteuse pour autant : le
        médecin lui coupe souvent la parole, ou dicte par-dessus.
        """
        # Annotations du STT (« [silence] », « (bruit) ») retirées ; le reste est gardé tel
        # quel (« 13/8 » doit rester intact pour l'extraction).
        texte = re.sub(r"\s+", " ", re.sub(r"\([^()]*\)|\[[^\[\]]*\]", " ", ev.text)).strip()
        if not re.search(r"[^\W_]", texte):
            texte = ""
        maintenant = time.monotonic()
        # Instant où la phrase captée s'est terminée (endpoint), sinon maintenant.
        capte = self._fin_parole if self._fin_parole is not None else maintenant
        self._fin_parole = None
        if not texte:
            return None
        part = self._overlap(texte, capte)
        if part >= ECHO_RATIO:
            logger.info(
                "Écho de l'agent ignoré (%d mots, %d %% repris de sa réplique)",
                len(_mots(texte)), part * 100,
            )
            return None
        raisons = [r for r, oui in (
            ("lexique récité", ev.doubtful),
            (f"{part:.0%} repris à l'agent", part >= DOUBT_RATIO),
        ) if oui]
        if raisons:
            logger.info(
                "Transcription douteuse (%s) : valeurs gardées « incertain »", ", ".join(raisons)
            )
        return Transcript(texte, "user", is_final=True, doubtful=bool(raisons))

    def _overlap(self, text: str, capte: float) -> float:
        """Part de la phrase finale reprise à ce que l'agent disait quand elle a été captée."""
        if self.echo_tail_s <= 0:
            return 0.0
        maintenant = time.monotonic()
        # Répliques audibles quand la phrase a été captée, ou finies depuis < `echo_tail_s`.
        recents = [
            m for m, fin, debut in self._dit
            if debut <= capte and fin + self.echo_tail_s >= capte
        ]
        self._dit = [d for d in self._dit if d[1] + 30 >= maintenant]  # borne la mémoire
        if not recents:
            return 0.0
        return agent_overlap(text, set().union(*recents))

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
    echo_tail_s: float = 1.5  # garde anti-écho ; 0 = désactivé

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
            echo_tail_s=self.echo_tail_s,
        )
