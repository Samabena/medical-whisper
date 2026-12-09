"""Adapter VAD Silero (VOX-14.2) — onnxruntime, modèle ONNX ≈ 2 Mo, CPU.

Deux briques :
- `SileroModel` : probabilité de parole d'une trame de 32 ms (512 échantillons à 16 kHz).
  La session ONNX est partagée ; l'état récurrent (et le contexte de 64 échantillons exigé
  par Silero v5) est propre à chaque flux.
- `VadEndpointer` : machine à états déterministe qui transforme ces probabilités en
  événements du port (`SpeechStart`, `ShortSilence`, `SpeechResumed`, `SpeechEnd`), avec
  pré-roll (le début de la phrase n'est pas coupé), durée minimale de parole (une toux ne
  compte pas), hystérésis et durée maximale de phrase. Testable sans modèle.

Le modèle `silero_vad.onnx` (snakers4/silero-vad, licence MIT) est embarqué dans ce paquet.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.application.ports.vad import (
    ShortSilence,
    SpeechEnd,
    SpeechResumed,
    SpeechStart,
    VadEvent,
)

SAMPLE_RATE = 16_000
FRAME_SAMPLES = 512  # 32 ms : taille de trame imposée par Silero à 16 kHz
FRAME_BYTES = FRAME_SAMPLES * 2
FRAME_MS = FRAME_SAMPLES * 1000 // SAMPLE_RATE  # 32
_CONTEXT_SAMPLES = 64  # Silero v5 : 64 échantillons de la trame précédente en tête

DEFAULT_MODEL_PATH = Path(__file__).with_name("silero_vad.onnx")

ProbFn = Callable[[bytes], float]


class SileroModel:
    """Session ONNX Silero partagée. `stream()` rend une fonction trame → probabilité."""

    def __init__(self, path: str | Path = "") -> None:
        import onnxruntime as ort  # import paresseux : le backend démarre sans en dépendre

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1  # trame de 32 ms : un fil suffit, pas de contention
        opts.inter_op_num_threads = 1
        self._session = ort.InferenceSession(
            str(path or DEFAULT_MODEL_PATH), sess_options=opts,
            providers=["CPUExecutionProvider"],
        )

    def stream(self) -> ProbFn:
        """Nouvel état récurrent (un par flux micro)."""
        import numpy as np

        state = np.zeros((2, 1, 128), dtype=np.float32)
        context = np.zeros((1, _CONTEXT_SAMPLES), dtype=np.float32)
        sr = np.array(SAMPLE_RATE, dtype=np.int64)

        def prob(frame: bytes) -> float:
            nonlocal state, context
            x = np.frombuffer(frame, dtype="<i2").astype(np.float32).reshape(1, -1) / 32768.0
            entree = np.concatenate([context, x], axis=1)
            out, state = self._session.run(None, {"input": entree, "state": state, "sr": sr})
            context = x[:, -_CONTEXT_SAMPLES:]
            return float(out[0][0])

        return prob


@dataclass
class VadEndpointer:
    """Découpe un flux PCM 16 kHz en phrases à partir d'une probabilité de parole par trame."""

    prob: ProbFn
    threshold: float = 0.5
    silence_ms: int = 900
    min_speech_ms: int = 380
    short_silence_ms: int = 250
    pre_roll_ms: int = 300
    tail_ms: int = 200  # silence gardé après la dernière trame voisée
    max_utterance_ms: int = 30_000
    # Pendant la phase « en attente » (voix pas encore confirmée), un silence plus long que
    # ceci annule le début : c'était un bruit court (toux, « hmm », claquement).
    onset_gap_ms: int = 200
    _pending: bytearray = field(default_factory=bytearray, repr=False)

    def __post_init__(self) -> None:
        self._etat = "idle"  # idle | onset | speech
        self._pre: list[bytes] = []  # pré-roll (trames avant le début de parole)
        self._buf = bytearray()  # audio de la phrase en cours
        self._voiced_ms = 0
        self._silent_ms = 0
        self._last_voiced_len = 0  # taille de _buf à la dernière trame voisée
        self._short_sent = False

    # --- Interface VadSession -------------------------------------------------
    def set_silence_ms(self, ms: int) -> None:
        self.silence_ms = max(FRAME_MS, int(ms))

    def process(self, pcm16k: bytes) -> list[VadEvent]:
        self._pending.extend(pcm16k)
        events: list[VadEvent] = []
        while len(self._pending) >= FRAME_BYTES:
            trame = bytes(self._pending[:FRAME_BYTES])
            del self._pending[:FRAME_BYTES]
            events.extend(self._trame(trame))
        return events

    def flush(self) -> list[VadEvent]:
        if self._pending:
            self._buf.extend(self._pending)
            self._pending.clear()
        if self._etat == "speech" or (self._etat == "onset" and self._voiced_ms > 0):
            return [self._fin(trim=False)]
        self._reset()
        return []

    # --- Machine à états ------------------------------------------------------
    def _trame(self, trame: bytes) -> list[VadEvent]:
        p = self.prob(trame)
        # Hystérésis : une fois la parole confirmée, on tolère une proba un peu plus basse.
        seuil = self.threshold - 0.15 if self._etat == "speech" else self.threshold
        voisee = p >= seuil

        if self._etat == "idle":
            if not voisee:
                self._pre.append(trame)
                if len(self._pre) * FRAME_MS > self.pre_roll_ms:
                    self._pre.pop(0)
                return []
            self._etat = "onset"
            self._buf = bytearray(b"".join(self._pre))
            self._pre = []
            self._voiced_ms = self._silent_ms = 0

        self._buf.extend(trame)
        if voisee:
            self._voiced_ms += FRAME_MS
            self._last_voiced_len = len(self._buf)
            reprise = self._etat == "speech" and self._short_sent
            self._silent_ms = 0
            self._short_sent = False
        else:
            self._silent_ms += FRAME_MS
            reprise = False

        if self._etat == "onset":
            if self._voiced_ms >= self.min_speech_ms:
                self._etat = "speech"
                return [SpeechStart()]
            if self._silent_ms > self.onset_gap_ms:
                self._reset()  # bruit court : rien n'est émis
            return []

        # etat == "speech"
        if reprise:
            return [SpeechResumed()]
        if self._silent_ms >= self.silence_ms:
            return [self._fin(trim=True)]
        if len(self._buf) // 2 * 1000 // SAMPLE_RATE >= self.max_utterance_ms:
            return [self._fin(trim=False)]
        if not voisee and not self._short_sent and self._silent_ms >= self.short_silence_ms:
            self._short_sent = True
            return [ShortSilence(self._audio_utile())]
        return []

    def _audio_utile(self) -> bytes:
        """Audio de la phrase, coupé `tail_ms` après la dernière trame voisée."""
        fin = min(len(self._buf), self._last_voiced_len + self.tail_ms * SAMPLE_RATE // 1000 * 2)
        return bytes(self._buf[:fin])

    def _fin(self, *, trim: bool) -> SpeechEnd:
        audio = self._audio_utile() if trim else bytes(self._buf)
        self._reset()
        return SpeechEnd(audio)

    def _reset(self) -> None:
        self._etat = "idle"
        self._pre = []
        self._buf = bytearray()
        self._voiced_ms = self._silent_ms = 0
        self._last_voiced_len = 0
        self._short_sent = False


@dataclass
class SileroVad:
    """`VadPort` : une session ONNX partagée, un `VadEndpointer` par flux micro."""

    model_path: str = ""
    threshold: float = 0.5
    silence_ms: int = 900
    min_speech_ms: int = 380
    short_silence_ms: int = 250
    max_utterance_ms: int = 30_000

    def __post_init__(self) -> None:
        self._model = SileroModel(self.model_path)

    def open(self) -> VadEndpointer:
        return VadEndpointer(
            prob=self._model.stream(),
            threshold=self.threshold,
            silence_ms=self.silence_ms,
            min_speech_ms=self.min_speech_ms,
            short_silence_ms=self.short_silence_ms,
            max_utterance_ms=self.max_utterance_ms,
        )
