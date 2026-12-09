"""Adapter STT WhisperLive (VOX-6.1) — client WebSocket vers le serveur faster-whisper.

Implémente `SttStreamPort` en parlant le protocole WhisperLive (collabora/WhisperLive) :
1. à l'ouverture, on envoie une config JSON (uid, langue, modèle, VAD, hotwords) ;
2. on streame l'audio en **float32 16 kHz** (conversion depuis PCM s16le) ;
3. le serveur renvoie des `segments` (texte + `completed`) → mappés en
   `SttPartial(stable)` / `SttFinal(words[conf])`, plus un `SttEndpoint` à la fin de parole.

Réseau réel ⇒ testé en `integration` (skippé sans serveur). En dev, on utilise le stub.
"""

from __future__ import annotations

import array
import asyncio
import json
import logging
import sys
import uuid
from dataclasses import dataclass, field

try:  # audioop : rééchantillonnage de qualité (stdlib, présent en 3.11).
    import audioop  # type: ignore
except ImportError:  # pragma: no cover — retiré en 3.13
    audioop = None  # type: ignore

from typing import TYPE_CHECKING

from app.application.ports.stt import (
    SttEndpoint,
    SttEvent,
    SttFinal,
    SttPartial,
    WordConf,
)
from app.domain.value_objects import Language

if TYPE_CHECKING:  # import runtime paresseux dans open() (démarrage léger)
    from app.infrastructure.stt.lexicon import Lexicon

WHISPER_RATE = 16000  # WhisperLive/faster-whisper attend du 16 kHz mono.

logger = logging.getLogger(__name__)

# Confiance mini d'un partiel pour être jugé « stable » (déclenchement spéculatif).
_STABLE_MIN_CONF = 0.6

# Au-dessus de cette proba de « non-parole », le segment est du silence → hallucination.
_NO_SPEECH_MAX = 0.6

# Phrases typiques hallucinées par Whisper sur du silence/bruit (artefacts d'entraînement
# vidéo). Comparées en minuscules, sans ponctuation de fin. Volontairement conservateur :
# le vrai garde-fou est la confiance + le VAD client ; on ne bloque que les artefacts francs.
_HALLUCINATIONS = frozenset(
    {
        "sous-titres réalisés par la communauté d'amara.org",
        "sous-titrage société radio-canada",
        "merci d'avoir regardé cette vidéo",
        "merci d'avoir regardé cette vidéo !",
        "abonnez-vous",
        "thanks for watching",
        "thank you for watching",
        "sous-titres réalisés para la communauté d'amara.org",
    }
)


def _confidence(seg: dict) -> float:
    """Confiance d'un segment : moyenne des probas de mots si dispo, sinon proba du segment."""
    mots = seg.get("words") or []
    if mots:
        probs = [float(w.get("probability", 1.0)) for w in mots]
        if probs:
            return sum(probs) / len(probs)
    return float(seg.get("probability", 1.0))


def _est_hallucination(texte: str) -> bool:
    """Vrai si le texte correspond à un artefact d'hallucination connu."""
    return texte.strip().rstrip(".!").strip().lower() in _HALLUCINATIONS


def _pcm16_to_float32_bytes(frame: bytes) -> bytes:
    """Convertit du PCM s16le mono en float32 LE [-1, 1] (format attendu par WhisperLive).

    Stdlib uniquement (`array`) — pas de dépendance numpy côté backend.
    """
    ints = array.array("h")  # signed short (16 bits)
    ints.frombytes(frame)
    if sys.byteorder == "big":  # l'entrée est little-endian ; corriger sur plateforme BE
        ints.byteswap()
    floats = array.array("f", (s / 32768.0 for s in ints))
    if sys.byteorder == "big":  # la sortie doit rester little-endian
        floats.byteswap()
    return floats.tobytes()


@dataclass
class WhisperLiveSession:
    """Session WhisperLive : pousse l'audio, lit les segments, émet des `SttEvent`."""

    ws: object  # websockets.WebSocketClientProtocol
    input_rate: int = WHISPER_RATE
    # Encodage envoyé au serveur : "float32" (WhisperLive collabora standard) ou
    # "pcm_s16le" (serveur custom qui prend du PCM brut + sample_rate en query).
    audio_format: str = "float32"
    # Confiance mini d'un final pour être accepté (anti-hallucination sur silence).
    min_final_confidence: float = 0.5
    _queue: asyncio.Queue = field(default_factory=asyncio.Queue)

    def __post_init__(self) -> None:
        self._closed = False
        self._last_partial = ""
        self._rate_state = None  # état du rééchantillonneur (audioop.ratecv)
        self._reader = asyncio.create_task(self._lire())

    def _to_16k_s16le(self, frame: bytes) -> bytes:
        """Rééchantillonne le PCM s16le mono entrant vers 16 kHz (no-op si déjà à 16 k)."""
        if self.input_rate == WHISPER_RATE or not frame:
            return frame
        if audioop is None:  # repli : décimation linéaire entière simple
            ratio = self.input_rate // WHISPER_RATE
            if ratio <= 1:
                return frame
            ints = array.array("h")
            ints.frombytes(frame)
            return array.array("h", ints[::ratio]).tobytes()
        converted, self._rate_state = audioop.ratecv(
            frame, 2, 1, self.input_rate, WHISPER_RATE, self._rate_state
        )
        return converted

    async def _lire(self) -> None:
        try:
            async for raw in self.ws:  # type: ignore[attr-defined]
                if isinstance(raw, bytes):
                    continue  # trames binaires (audio écho) ignorées
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if msg.get("message") in {"SERVER_READY", "WAIT"}:
                    continue
                for seg in msg.get("segments", []):
                    await self._emettre_segment(seg)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Lecture WhisperLive interrompue : %r", exc)
        finally:
            await self._queue.put(None)

    async def _emettre_segment(self, seg: dict) -> None:
        texte = (seg.get("text") or "").strip()
        logger.debug(
            "Segment WhisperLive : completed=%s no_speech=%.2f prob=%.2f texte=%r",
            seg.get("completed"), float(seg.get("no_speech_prob", 0.0)),
            float(seg.get("probability", 1.0)), texte,
        )
        if not texte:
            return
        if seg.get("completed"):
            # Anti-hallucination : Whisper invente du texte sur du silence/bruit. On rejette
            # un final si la proba de non-parole est haute, si la confiance est trop basse,
            # ou s'il matche un artefact connu → n'alimente ni l'agent ni l'extraction.
            no_speech = float(seg.get("no_speech_prob", 0.0))
            conf = _confidence(seg)
            if no_speech >= _NO_SPEECH_MAX or conf < self.min_final_confidence or _est_hallucination(texte):
                logger.debug(
                    "Final ignoré (hallucination probable : no_speech=%.2f conf=%.2f) : %r",
                    no_speech, conf, texte,
                )
                return
            mots = [
                WordConf(w.get("word", ""), float(w.get("probability", 1.0)))
                for w in seg.get("words", [])
            ]
            await self._queue.put(SttFinal(texte, mots))
        elif texte != self._last_partial:
            self._last_partial = texte
            conf = float(seg.get("probability", 1.0))
            await self._queue.put(SttPartial(texte, stable=conf >= _STABLE_MIN_CONF))

    async def send_audio(self, frame: bytes) -> None:
        if self._closed:
            return
        frame = self._to_16k_s16le(frame)
        if self.audio_format == "float32":
            frame = _pcm16_to_float32_bytes(frame)  # WhisperLive standard
        await self.ws.send(frame)  # type: ignore[attr-defined]  # sinon PCM s16le brut

    async def end_turn(self) -> None:
        # Fin de parole explicite (bouton « Fin de tour ») : on demande au serveur de
        # finaliser MAINTENANT (utile si le bruit de fond du micro empêche le VAD de
        # détecter le silence), puis on signale l'endpoint local.
        if not self._closed:
            try:
                await self.ws.send("END_OF_AUDIO")  # type: ignore[attr-defined]
            except Exception as exc:  # noqa: BLE001
                logger.debug("Envoi END_OF_AUDIO impossible : %s", exc)
        await self._queue.put(SttEndpoint())

    async def events(self):
        while True:
            ev: SttEvent | None = await self._queue.get()
            if ev is None:
                return
            yield ev

    async def close(self) -> None:
        self._closed = True
        if not self._reader.done():
            self._reader.cancel()
        try:
            await self.ws.close()  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            logger.debug("Fermeture WhisperLive : %s", exc)


@dataclass
class WhisperLiveStream:
    """Fabrique de sessions WhisperLive (réutilise l'URL/modèle ; une WS par session)."""

    url: str
    model: str = "large-v3"
    input_rate: int = WHISPER_RATE  # taux de l'audio entrant (rééchantillonné → 16 k)
    min_final_confidence: float = 0.5  # anti-hallucination (transmis à chaque session)
    # Lexique global (noms africains/ivoiriens + médical), fusionné APRÈS les hotwords
    # du formulaire et borné (fenêtre de prompt Whisper ~224 tokens). Cf. stt/lexicon/.
    lexicon: Lexicon | None = None
    max_hotwords: int = 100
    initial_prompt: str = ""  # prompt de domaine faster-whisper (optionnel)

    async def open(self, *, language: Language, hotwords: list[str]) -> WhisperLiveSession:
        import websockets

        from app.infrastructure.stt.lexicon import Lexicon, merge_hotwords

        # Formulaire prioritaire, lexique global en complément, cap dur.
        mots = merge_hotwords(hotwords, self.lexicon or Lexicon(), self.max_hotwords)
        ws = await websockets.connect(self.url, max_size=None)
        config = {
            "uid": str(uuid.uuid4()),
            "language": language.value,
            "task": "transcribe",
            "model": self.model,
            "use_vad": True,
            "send_last_n_segments": 1,
        }
        if mots:
            config["hotwords"] = " ".join(mots)
        if self.initial_prompt:
            config["initial_prompt"] = self.initial_prompt
        await ws.send(json.dumps(config))
        return WhisperLiveSession(
            ws=ws, input_rate=self.input_rate, min_final_confidence=self.min_final_confidence
        )
