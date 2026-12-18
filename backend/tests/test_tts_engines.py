"""Routage des voix vers plusieurs serveurs TTS au contrat de piper-server (Chatterbox…)."""

from __future__ import annotations

from app.infrastructure.tts.piper_http import PiperHttpTts

TTS = PiperHttpTts(
    url="http://piper:5000/",
    voice="C:/voices/fr_FR-siwis-medium.onnx",
    engines={"chatterbox": "http://127.0.0.1:5100/"},
)


def test_voix_prefixee_va_au_moteur_declare():
    assert TTS._cible("chatterbox:femme40") == ("http://127.0.0.1:5100", "femme40")


def test_voix_vide_ou_chemin_onnx_reste_sur_piper():
    # Un chemin Windows contient « : » sans être un préfixe de moteur.
    assert TTS._cible("") == ("http://piper:5000", "C:/voices/fr_FR-siwis-medium.onnx")
    assert TTS._cible("D:/autre.onnx") == ("http://piper:5000", "D:/autre.onnx")


def test_prefixe_inconnu_reste_sur_piper():
    assert TTS._cible("inconnu:x") == ("http://piper:5000", "inconnu:x")
