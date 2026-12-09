"""Port `vad` et adapter Silero (VOX-14.2)."""

from __future__ import annotations

import array
import random
import wave
from pathlib import Path

import pytest

from app.application.ports.vad import (
    ShortSilence,
    SpeechEnd,
    SpeechResumed,
    SpeechStart,
    VadPort,
    VadSession,
)
from app.infrastructure.vad.silero import FRAME_BYTES, FRAME_MS, VadEndpointer

FIXTURES = Path(__file__).parent / "fixtures" / "vad"


def _ms(ms: int, amplitude: int) -> bytes:
    """Trames entières de `ms` millisecondes, amplitude constante (0 = silence)."""
    n = (ms // FRAME_MS) * FRAME_BYTES // 2
    return array.array("h", [amplitude] * n).tobytes()


def voix(ms: int) -> bytes:
    return _ms(ms, 6000)


def silence(ms: int) -> bytes:
    return _ms(ms, 0)


def _fausse_proba(trame: bytes) -> float:
    """Faux modèle : trame non nulle = parole."""
    return 1.0 if any(trame) else 0.0


def _endpointer(**kw) -> VadEndpointer:
    return VadEndpointer(prob=_fausse_proba, **kw)


def _types(events) -> list[type]:
    return [type(e) for e in events]


# --- Machine à états (sans modèle) --------------------------------------------
def test_phrase_complete_debut_pause_courte_puis_fin():
    vad = _endpointer(silence_ms=900, min_speech_ms=380, short_silence_ms=250)
    ev = vad.process(silence(320) + voix(1000) + silence(1000))
    assert _types(ev) == [SpeechStart, ShortSilence, SpeechEnd]
    fin = ev[-1]
    # pré-roll (≤ 300 ms) + parole (1 s) + traîne (≤ 200 ms), sans tout le silence final
    duree_ms = len(fin.audio) // 2 * 1000 // 16_000
    assert 1000 <= duree_ms <= 1000 + 300 + 200 + FRAME_MS


def test_toux_courte_ignoree():
    vad = _endpointer(min_speech_ms=380)
    assert vad.process(silence(200) + voix(160) + silence(1500)) == []


def test_reprise_apres_pause_courte():
    vad = _endpointer(silence_ms=900, short_silence_ms=250)
    ev = vad.process(voix(600) + silence(400) + voix(500) + silence(1000))
    assert _types(ev) == [SpeechStart, ShortSilence, SpeechResumed, ShortSilence, SpeechEnd]
    assert len(ev[1].audio) < len(ev[-1].audio)  # la phrase finale contient la reprise


def test_seuil_de_silence_modifiable_a_chaud_pour_l_epellation():
    vad = _endpointer(silence_ms=900)
    vad.set_silence_ms(1500)
    ev = vad.process(voix(500) + silence(1200))  # pause entre deux lettres
    assert SpeechEnd not in _types(ev)
    assert _types(vad.process(silence(400))) == [SpeechEnd]


def test_flush_clot_la_phrase_en_cours():
    vad = _endpointer()
    assert _types(vad.process(voix(600))) == [SpeechStart]
    (fin,) = vad.flush()
    assert isinstance(fin, SpeechEnd) and len(fin.audio) >= len(voix(600))
    assert vad.flush() == []  # plus rien en cours


def test_duree_maximale_force_la_fin():
    vad = _endpointer(max_utterance_ms=2000)
    assert SpeechEnd in _types(vad.process(voix(2500)))


def test_trames_de_taille_quelconque():
    vad = _endpointer()
    flux = voix(800) + silence(1000)
    events = []
    for i in range(0, len(flux), 777):  # découpage qui ne tombe pas sur les trames
        events += vad.process(flux[i:i + 777])
    assert _types(events) == [SpeechStart, ShortSilence, SpeechEnd]


def test_respecte_le_port():
    assert isinstance(_endpointer(), VadSession)


# --- Modèle Silero réel (ONNX embarqué) ---------------------------------------
onnx = pytest.importorskip("onnxruntime")


@pytest.fixture(scope="module")
def silero():
    from app.infrastructure.vad.silero import SileroVad

    return SileroVad()


def _wav(nom: str) -> bytes:
    with wave.open(str(FIXTURES / nom), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16_000, 1, 2)
        return w.readframes(w.getnframes())


def test_silero_respecte_le_port(silero):
    assert isinstance(silero, VadPort)


def test_silero_silence(silero):
    assert silero.open().process(silence(2000)) == []


def test_silero_toux_courte(silero):
    rnd = random.Random(7)
    bruit = array.array("h", (rnd.randint(-12000, 12000) for _ in range(16_000 * 15 // 100)))
    vad = silero.open()
    assert SpeechStart not in _types(vad.process(silence(500) + bruit.tobytes() + silence(1500)))


def test_silero_phrase(silero):
    vad = silero.open()
    ev = vad.process(_wav("phrase_fr.wav"))
    assert _types(ev)[0] is SpeechStart
    fins = [e for e in ev if isinstance(e, SpeechEnd)]
    assert fins, _types(ev)
    # la phrase (≈ 4 s de parole) est rendue en un ou deux morceaux, sans le silence autour
    total_s = sum(len(f.audio) for f in fins) / 32_000
    assert 3.0 <= total_s <= 5.0
