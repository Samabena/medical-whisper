"""Rééchantillonnage commun (VOX-14.1)."""

from __future__ import annotations

import array
import math

import pytest

from app.infrastructure.audio.resample import Resampler


def _sinus(rate: int, freq: float = 440.0, seconds: float = 0.5) -> bytes:
    n = int(rate * seconds)
    return array.array(
        "h", (int(12000 * math.sin(2 * math.pi * freq * i / rate)) for i in range(n))
    ).tobytes()


def test_meme_taux_rend_la_trame_intacte():
    trame = _sinus(16_000)
    r = Resampler(16_000)
    assert r.passthrough and r.convert(trame) is trame
    assert r.convert(b"") == b""


def test_24k_vers_16k_par_trames_garde_la_duree():
    r = Resampler(24_000)
    source = _sinus(24_000, seconds=1.0)
    taille = 2 * 2048  # trames de 2048 échantillons, comme le micro
    sortie = b"".join(r.convert(source[i:i + taille]) for i in range(0, len(source), taille))
    # 1 s à 24 kHz → ~16 000 échantillons (à quelques échantillons près, état du filtre)
    assert abs(len(sortie) // 2 - 16_000) <= 4


def test_48k_vers_16k_garde_le_signal():
    r = Resampler(48_000)
    sortie = array.array("h")
    sortie.frombytes(r.convert(_sinus(48_000)))
    assert max(abs(s) for s in sortie) > 8000  # le sinus n'est pas écrasé


def test_taux_invalide_refuse():
    with pytest.raises(ValueError):
        Resampler(0)
