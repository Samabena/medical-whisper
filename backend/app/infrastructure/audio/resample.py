"""Rééchantillonnage PCM s16le mono (VOX-14.1) — commun à WhisperLive, Silero et Omni.

Le micro peut arriver à 24 kHz (ou autre) alors que Whisper, Silero VAD et Qwen3-Omni
attendent du **16 kHz**. `Resampler` garde l'état du filtre entre deux trames (pas de
craquement aux jointures). Stdlib uniquement : `audioop.ratecv` (présent en 3.11/3.12) ;
repli par décimation entière si `audioop` est absent (Python 3.13+).
"""

from __future__ import annotations

import array

try:  # audioop : rééchantillonnage de qualité (stdlib, présent en 3.11).
    import audioop  # type: ignore
except ImportError:  # pragma: no cover — retiré en 3.13
    audioop = None  # type: ignore

TARGET_RATE = 16_000


class Resampler:
    """Convertit un flux PCM s16le mono de `input_rate` vers `output_rate` (16 kHz par défaut).

    No-op si les deux taux sont égaux. Une instance par flux : l'état est propre à la session.
    """

    def __init__(self, input_rate: int, output_rate: int = TARGET_RATE) -> None:
        if input_rate <= 0 or output_rate <= 0:
            raise ValueError("Les taux d'échantillonnage doivent être positifs.")
        self.input_rate = input_rate
        self.output_rate = output_rate
        self._state = None  # état de audioop.ratecv

    @property
    def passthrough(self) -> bool:
        return self.input_rate == self.output_rate

    def convert(self, frame: bytes) -> bytes:
        if self.passthrough or not frame:
            return frame
        if audioop is None:  # repli : décimation linéaire entière simple
            ratio = self.input_rate // self.output_rate
            if ratio <= 1:
                return frame
            ints = array.array("h")
            ints.frombytes(frame)
            return array.array("h", ints[::ratio]).tobytes()
        converted, self._state = audioop.ratecv(
            frame, 2, 1, self.input_rate, self.output_rate, self._state
        )
        return converted
