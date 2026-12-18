"""Serveur TTS Chatterbox Multilingual — HTTP, GPU. Même contrat que `piper-server/`.

But : faire parler l'agent avec une voix clonée (référence courte, ex. « femme40 ») sans
changer le backend : il l'appelle par l'adapter `piper_http`, comme Piper.

Contrat (identique à piper-server) :
  GET  /health      → 200 "ok" quand le modèle et les voix sont chargés, 503 sinon
  POST /synthesize  → body {"text": "...", "voice": "<nom>"} → 200 audio/wav (22 050 Hz)
  POST /stream      → même body ; réponse chunked, PCM s16le mono à 22 050 Hz
                      (X-Sample-Rate), émis phrase par phrase au fil de l'eau.

Chatterbox produit du 24 kHz : on rééchantillonne à 22 050 Hz, le taux du contrat de
streaming du backend (`TTS_SAMPLE_RATE`). Licence MIT ; chaque sortie porte le
filigrane Perth inaudible ajouté par Chatterbox.

Voix : CB_VOICES='{"femme40": "/opt/f5/ref/femme40_ref.wav"}' (nom → extrait de référence),
CB_DEFAULT_VOICE=femme40. Réglage « posé » par défaut (CB_CFG_WEIGHT=0.3,
CB_EXAGGERATION=0.5). Aucune donnée persistée : l'audio reste en mémoire.

Lancer :  python server.py --host 127.0.0.1 --port 5100
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import re
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import torch
import torchaudio.functional as AF
from chatterbox.mtl_tts import ChatterboxMultilingualTTS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("chatterbox-server")

OUT_SR = 22050  # contrat de streaming du backend
VOICES: dict[str, str] = json.loads(
    os.environ.get("CB_VOICES", '{"femme40": "/opt/f5/ref/femme40_ref.wav"}')
)
DEFAULT_VOICE = os.environ.get("CB_DEFAULT_VOICE", "femme40")
LANGUAGE = os.environ.get("CB_LANGUAGE", "fr")
EXAGGERATION = float(os.environ.get("CB_EXAGGERATION", "0.5"))
CFG_WEIGHT = float(os.environ.get("CB_CFG_WEIGHT", "0.3"))

_model: ChatterboxMultilingualTTS | None = None
_conds: dict = {}  # nom de voix → conditionnement préparé une fois (référence déjà encodée)
_lock = threading.Lock()  # un seul passage GPU à la fois

# Fin de phrase suivie d'un espace : on synthétise phrase par phrase pour un 1er son rapide.
_PHRASE = re.compile(r"(?<=[.!?…;:])\s+")


def phrases(text: str) -> list[str]:
    """Découpe en phrases ; une phrase très courte (« D'accord. ») rejoint la suivante."""
    morceaux = [p.strip() for p in _PHRASE.split(text) if p.strip()]
    out: list[str] = []
    for p in morceaux:
        if out and len(out[-1]) < 12:
            out[-1] = f"{out[-1]} {p}"
        else:
            out.append(p)
    return out or [text.strip()]


def _voice_name(voice: str) -> str:
    nom = voice or DEFAULT_VOICE
    if nom not in _conds:
        raise ValueError(f"voix inconnue : {nom!r} (connues : {sorted(_conds)})")
    return nom


def synth_pcm(text: str, voice: str) -> bytes:
    """Une phrase → PCM s16le mono à 22 050 Hz."""
    assert _model is not None
    nom = _voice_name(voice)
    with _lock:
        _model.conds = _conds[nom]
        t0 = time.perf_counter()
        wav = _model.generate(
            text, language_id=LANGUAGE, exaggeration=EXAGGERATION, cfg_weight=CFG_WEIGHT
        )
        wav = AF.resample(wav.detach().cpu().float(), _model.sr, OUT_SR)
    log.info("%.2f s pour %.2f s de voix : %r", time.perf_counter() - t0,
             wav.shape[-1] / OUT_SR, text[:60])
    return (wav.clamp(-1, 1) * 32767).to(torch.int16).numpy().tobytes()


def load() -> None:
    global _model
    t0 = time.perf_counter()
    _model = ChatterboxMultilingualTTS.from_pretrained(device="cuda")
    for nom, ref in VOICES.items():
        _model.prepare_conditionals(ref, exaggeration=EXAGGERATION)
        _conds[nom] = _model.conds
    log.info("Modèle et voix %s chargés en %.1f s", sorted(_conds), time.perf_counter() - t0)
    # Chauffe : la toute première génération est très lente (≈ 15 s), pas en session.
    synth_pcm("Bonjour docteur, je vous écoute.", DEFAULT_VOICE)
    log.info("Chauffe terminée")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        log.info("%s - %s", self.address_string(), fmt % args)

    def do_GET(self) -> None:
        if self.path.rstrip("/") == "/health":
            ok = _model is not None and DEFAULT_VOICE in _conds
            self._send(200 if ok else 503, b"ok" if ok else b"loading", "text/plain")
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:
        route = self.path.rstrip("/")
        if route not in ("/synthesize", "/stream"):
            self._send(404, b"not found", "text/plain")
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length) or b"{}")
            text = (payload.get("text") or "").strip()
            voice = payload.get("voice") or ""
            _voice_name(voice)
        except (ValueError, TypeError) as exc:
            self._send(400, json.dumps({"error": str(exc)}).encode(), "application/json")
            return
        if not text:
            self._send(400, b'{"error":"champ text requis"}', "application/json")
            return
        if route == "/stream":
            self._stream(text, voice)
            return
        try:
            pcm = b"".join(synth_pcm(p, voice) for p in phrases(text))
        except Exception as exc:  # noqa: BLE001
            log.exception("Synthèse KO")
            self._send(500, json.dumps({"error": str(exc)}).encode(), "application/json")
            return
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(OUT_SR)
            w.writeframes(pcm)
        self._send(200, buf.getvalue(), "audio/wav")

    def _stream(self, text: str, voice: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("X-Sample-Rate", str(OUT_SR))
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            for p in phrases(text):
                pcm = synth_pcm(p, voice)
                if pcm:
                    self._chunk(pcm)
            self._chunk(b"")
        except Exception:  # noqa: BLE001 — flux commencé : on ne peut que couper
            log.exception("Streaming KO (flux interrompu)")
            try:
                self.wfile.write(b"0\r\n\r\n")
            except Exception:  # noqa: BLE001
                pass

    def _chunk(self, data: bytes) -> None:
        self.wfile.write(f"{len(data):X}\r\n".encode("ascii"))
        if data:
            self.wfile.write(data)
        self.wfile.write(b"\r\n")
        self.wfile.flush()

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")  # jamais exposé : accès par tunnel SSH
    ap.add_argument("--port", type=int, default=5100)
    args = ap.parse_args()
    load()
    log.info("Serveur Chatterbox sur http://%s:%d (voix : %s, réglage cfg=%.2f exag=%.2f)",
             args.host, args.port, sorted(_conds), CFG_WEIGHT, EXAGGERATION)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
