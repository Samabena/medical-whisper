"""Agent vocal **Omni** (VOX-14.5) — Silero VAD → Qwen3-Omni (transcription + réponse) → Piper.

Remplace le STT en streaming (WhisperLive) par deux briques :
- le **VAD du backend** (`VadPort`, Silero) découpe le flux micro en phrases ;
- **Qwen3-Omni** (`UtteranceTranscriberPort`) transcrit chaque phrase terminée, avec le
  lexique du formulaire dans la consigne (il n'a pas de hotwords).

`OmniSttSession` expose ce couple comme un `SttSession` ordinaire (`SttEndpoint` puis
`SttFinal`), si bien que `OmniSpeechSession` réutilise tout le sandwich (TTS par phrase,
récap imposé, contexte du formulaire, panne du GPU) : l'orchestrateur et le domaine ne
changent pas. Seule différence côté réponse : l'audio de la phrase est joint à la requête
de l'agent (VOX-14.4).

Latence : dès la **pause courte** (`ShortSilence`, ≈ 250 ms), la transcription démarre en
spéculatif ; si la parole reprend (`SpeechResumed`) elle est annulée, sinon son résultat
est repris tel quel à la fin de phrase (≈ 900 ms) — l'audio est alors identique.

Pas de transcript partiel pendant que le médecin parle : le texte arrive phrase par phrase.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Callable, ClassVar, Sequence

from app.application.forms.prompt_builder import (
    build_spelling_transcription_prompt,
    build_transcription_instruction,
    is_only_form_term,
    mostly_terms,
    recites_terms,
)
from app.application.live.spelling_mode import is_respelling
from app.application.ports.llm import LlmError, LlmUnavailableError
from app.application.ports.speech_agent import LLM_UNAVAILABLE, SpeechError, SpeechEndpoint
from app.application.ports.stt import SttEndpoint, SttEvent, SttFinal, UtteranceTranscriberPort
from app.application.ports.tts import TtsPort
from app.application.ports.vad import (
    ShortSilence,
    SpeechEnd,
    SpeechResumed,
    VadEvent,
    VadPort,
    VadSession,
)
from app.domain.value_objects import Language
from app.infrastructure.audio.resample import Resampler
from app.infrastructure.speech.sandwich import ReplyFactory, SandwichSpeechSession

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class UtteranceFinal(SttFinal):
    """Final d'une phrase découpée par le VAD, avec son audio (joint à la réponse d'Omni)."""

    audio: bytes = b""


class _Panne:
    """Marqueur interne : le GPU ne répond plus (remonté par `events()`)."""

    def __init__(self, exc: LlmUnavailableError) -> None:
        self.exc = exc


MAX_WORDS_PER_S = 4.5  # débit de parole rapide ; au-delà, le texte ne vient pas de l'audio


def plausible(texte: str, audio_s: float) -> bool:
    """Le texte peut-il avoir été prononcé dans `audio_s` secondes ? (marge de 2 mots)"""
    return len(texte.split()) <= 2 + MAX_WORDS_PER_S * audio_s


class OmniSttSession:
    """`SttSession` : VAD Silero + transcription d'une phrase complète par Omni."""

    def __init__(
        self,
        *,
        vad: VadSession,
        transcriber: UtteranceTranscriberPort,
        prompt: str,
        spelling_prompt: str,
        terms: Sequence[str] = (),
        form_terms: Sequence[str] = (),
        plain_prompt: str = "",
        input_rate: int = 16_000,
        silence_ms: int = 900,
        spelling_silence_ms: int = 1500,
    ) -> None:
        self._vad = vad
        self._transcriber = transcriber
        self._prompt = prompt
        self._spelling_prompt = spelling_prompt
        self._terms = list(terms)  # liste présente dans prompt (détection de récitation)
        self._form_terms = list(form_terms)  # ceux du formulaire seulement (libellés, choix)
        self._plain_prompt = plain_prompt  # même consigne, sans la liste
        self._spelling = False
        self._answering = False  # épellation relue : on attend « oui » ou « non »
        self._silence_ms = silence_ms
        self._spelling_silence_ms = spelling_silence_ms
        self._resampler = Resampler(input_rate)
        self._out: asyncio.Queue[SttEvent | _Panne | None] = asyncio.Queue()
        # Phrases à transcrire, chacune avec la spéculation lancée à sa pause courte.
        self._phrases: asyncio.Queue[tuple[bytes, asyncio.Task[str] | None, float]] = asyncio.Queue()
        self._spec: tuple[bytes, asyncio.Task[str]] | None = None  # (audio, transcription)
        self._closed = False
        self._worker = asyncio.create_task(self._transcrire_en_ordre())

    # --- Consigne ---------------------------------------------------------------
    def _consigne(self) -> str:
        return self._spelling_prompt if self._spelling else self._prompt

    async def set_spelling_mode(self, on: bool, *, answering: bool = False) -> None:
        """Épellation : consigne « lettres seulement » et pauses plus longues entre lettres.

        `answering` : écoute normale de la réponse à la relecture, pauses longues gardées (le
        médecin peut épeler à nouveau)."""
        self._spelling, self._answering = on, on and answering
        self._vad.set_silence_ms(self._spelling_silence_ms if on else self._silence_ms)
        self._annuler_spec()  # une spéculation lancée avec l'autre consigne ne vaut plus

    # --- Interface SttSession --------------------------------------------------
    async def send_audio(self, frame: bytes) -> None:
        if self._closed:
            return
        self._traiter(self._vad.process(self._resampler.convert(frame)))

    async def end_turn(self) -> None:
        events = self._vad.flush()
        self._traiter(events)
        if not any(isinstance(e, SpeechEnd) for e in events):
            await self._out.put(SttEndpoint())  # fin de tour sans phrase en cours

    async def events(self):
        while True:
            ev = await self._out.get()
            if ev is None:
                return
            if isinstance(ev, _Panne):
                raise ev.exc
            yield ev

    async def close(self) -> None:
        self._closed = True
        self._annuler_spec()
        while not self._phrases.empty():  # phrases en attente : leurs spéculations aussi
            _, spec, _ = self._phrases.get_nowait()
            if spec is not None:
                spec.cancel()
        if not self._worker.done():
            self._worker.cancel()
        await asyncio.gather(self._worker, return_exceptions=True)
        await self._out.put(None)

    # --- Événements du VAD -----------------------------------------------------
    def _traiter(self, events: list[VadEvent]) -> None:
        for ev in events:
            if isinstance(ev, ShortSilence):
                self._annuler_spec()
                self._spec = (ev.audio, asyncio.create_task(self._transcrire(ev.audio)))
            elif isinstance(ev, SpeechResumed):
                self._annuler_spec()
            elif isinstance(ev, SpeechEnd):
                spec, self._spec = self._spec, None
                tache = None
                if spec is not None:
                    if spec[0] == ev.audio:
                        tache = spec[1]  # pas de parole depuis la pause : même audio
                    else:
                        spec[1].cancel()
                self._phrases.put_nowait((ev.audio, tache, time.perf_counter()))

    def _annuler_spec(self) -> None:
        if self._spec is not None:
            self._spec[1].cancel()
            self._spec = None

    async def _transcrire(self, audio: bytes) -> tuple[str, bool]:
        """(texte, douteux). Douteux : le modèle a récité son lexique sur cette phrase."""
        if self._answering and self._plain_prompt:
            texte = await self._transcriber.transcribe(audio, prompt=self._plain_prompt)
            if not is_respelling(texte):
                return texte, False
            # Le médecin épelle à nouveau sans dire « non » : la consigne des lettres est plus sûre.
            return await self._transcriber.transcribe(audio, prompt=self._spelling_prompt), False
        consigne = self._consigne()
        texte = await self._transcriber.transcribe(audio, prompt=consigne)
        if consigne != self._prompt or not self._plain_prompt:
            return texte, False
        if not (
            recites_terms(texte, self._terms)
            or mostly_terms(texte, self._terms)
            or is_only_form_term(texte, self._form_terms)
        ):
            return texte, False
        # Le modèle a recopié le lexique : ce texte n'a pas été prononcé, il ne doit jamais
        # atteindre le formulaire. Seconde écoute sans liste (donc sans récitation possible),
        # marquée douteuse : sur une phrase aussi mal entendue, rien n'est « confiant ».
        logger.warning("Omni : récitation du lexique détectée, phrase retranscrite sans lexique.")
        return await self._transcriber.transcribe(audio, prompt=self._plain_prompt), True

    async def _transcrire_en_ordre(self) -> None:
        """Une phrase à la fois, dans l'ordre : endpoint puis final."""
        while True:
            audio, spec, t_fin = await self._phrases.get()
            await self._out.put(SttEndpoint())
            try:
                if spec is not None and not spec.cancelled():
                    texte, douteux = await spec  # transcription spéculative reprise telle quelle
                else:
                    texte, douteux = await self._transcrire(audio)
            except asyncio.CancelledError:
                if self._closed:
                    raise
                continue
            except LlmUnavailableError as exc:
                await self._out.put(_Panne(exc))
                return
            except LlmError as exc:  # requête refusée : la phrase est perdue, pas la session
                logger.warning("Transcription Omni en échec : %s", exc)
                continue
            logger.debug(
                # Jamais le texte (parole du médecin) : LOG_LEVEL=DEBUG n'est pas bridé par
                # REAL_PATIENT_DATA. Pour le lire en dev : LOG_TRANSCRIPTS=true (orchestrateur).
                "Omni transcription : audio=%.2f s, spéculative=%s, %d ms après la fin de "
                "phrase, mode=%s, %d mots",
                len(audio) / 32_000,
                spec is not None and not spec.cancelled(),
                (time.perf_counter() - t_fin) * 1000,
                "épellation" if self._spelling else "normal",
                len(texte.split()),
            )
            if texte.strip() and not plausible(texte, len(audio) / 32_000):
                # Paragraphe entier « entendu » dans une seconde de bruit : Omni a inventé.
                logger.warning(
                    "Omni : transcription rejetée, %d mots pour %.1f s d'audio (invention).",
                    len(texte.split()), len(audio) / 32_000,
                )
                continue
            if texte.strip():
                await self._out.put(UtteranceFinal(texte.strip(), audio=audio, doubtful=douteux))


class OmniSpeechSession(SandwichSpeechSession):
    """Session sandwich dont le STT est `OmniSttSession` ; la réponse reçoit l'audio."""

    release_warm: Callable[[], None] = staticmethod(lambda: None)

    async def close(self) -> None:
        self.release_warm()
        await super().close()

    async def _pump_stt(self) -> None:
        try:
            async for ev in self._stt_events():
                if isinstance(ev, SttEndpoint):
                    self._fin_parole = time.monotonic()
                    await self._out.put(SpeechEndpoint())
                elif isinstance(ev, SttFinal):
                    # Mêmes filtres que le sandwich : écho, texte vide, phrase douteuse.
                    tr = self._accueillir(ev)
                    if tr is None:
                        continue
                    await self._out.put(tr)
                    # Hors collecte (correction, récap, épellation), l'orchestrateur pilote.
                    if self._phase == "collecte":
                        audio = ev.audio if isinstance(ev, UtteranceFinal) else None
                        await self._dire(self.reply.reply(tr.text, audio=audio), amorce=True)
        except asyncio.CancelledError:
            raise
        except LlmUnavailableError as exc:
            logger.warning("Omni indisponible (transcription) : %s", exc)
            await self._out.put(SpeechError(str(exc), code=LLM_UNAVAILABLE))
        except Exception as exc:  # noqa: BLE001
            await self._out.put(SpeechError(str(exc)))
        finally:
            await self._out.put(None)


TermsFn = Callable[[list[str]], list[str]]


@dataclass
class OmniSpeechAgent:
    """Fabrique d'agents Omni : VAD + transcripteur Omni + TTS + fabrique de réponses."""

    # Le découpage en phrases se fait ICI (Silero) : le client doit streamer le micro en
    # continu, sans filtrer le silence ni envoyer `end_turn` (annoncé par `session_config`).
    server_vad: ClassVar[bool] = True

    vad: VadPort
    transcriber: UtteranceTranscriberPort
    tts: TtsPort
    reply_factory: ReplyFactory
    input_rate: int = 16_000
    silence_ms: int = 900
    spelling_silence_ms: int = 1500
    clause_min_chars: int = 60
    fillers: tuple[str, ...] = ()  # VOX-22.3
    filler_delay_ms: int = 0
    turn_hold_ms: int = 0  # VOX-22.2
    echo_tail_s: float = 1.5  # garde anti-écho (sandwich) ; 0 = désactivé
    # Termes de la consigne à partir des hotwords du formulaire (ex. + lexique global borné).
    terms: TermsFn = field(default=lambda mots: mots)
    # Garde les connexions vers Omni ouvertes pendant une session ; rend de quoi arrêter.
    keep_warm: Callable[[], Callable[[], None]] = field(default=lambda: lambda: None)

    async def open(
        self,
        *,
        persona: str,
        voice: str,
        language: Language,
        hotwords: list[str] | None = None,
    ) -> OmniSpeechSession:
        du_formulaire = list(hotwords or [])
        termes = self.terms(du_formulaire)
        stt = OmniSttSession(
            vad=self.vad.open(),
            transcriber=self.transcriber,
            prompt=build_transcription_instruction(language, termes),
            plain_prompt=build_transcription_instruction(language, []),
            terms=termes,
            form_terms=du_formulaire,
            spelling_prompt=build_spelling_transcription_prompt(language),
            input_rate=self.input_rate,
            silence_ms=self.silence_ms,
            spelling_silence_ms=self.spelling_silence_ms,
        )
        session = OmniSpeechSession(
            stt=stt,
            tts=self.tts,
            reply=self.reply_factory(persona, language),
            voice=voice,
            language=language,
            clause_min_chars=self.clause_min_chars,
            fillers=self.fillers,
            filler_delay_ms=self.filler_delay_ms,
            turn_hold_ms=self.turn_hold_ms,
            echo_tail_s=self.echo_tail_s,
        )
        session.release_warm = self.keep_warm()
        return session
