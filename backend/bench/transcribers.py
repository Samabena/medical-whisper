"""Transcripteurs comparés par le banc d'essai (BENCH-13.1 / 13.3).

- `SttStreamTranscriber` : n'importe quel `SttStreamPort` (WhisperLive avec hotwords) ; l'audio
  est poussé par trames de 100 ms puis `end_turn`, on attend le final.
- `UtteranceTranscriber` : n'importe quel `UtteranceTranscriberPort` (Omni) ; on mesure ainsi
  exactement l'adapter du produit (`OmniTranscriber`), avec la consigne du produit.

Chaque transcripteur rend `(texte, durée_ms)` où la durée court de la fin de l'audio au final.
"""

from __future__ import annotations

import asyncio
import time
from typing import Protocol

from app.application.forms.prompt_builder import build_transcription_prompt
from app.application.ports.stt import SttFinal, SttStreamPort, UtteranceTranscriberPort
from app.domain.entities import FormDefinition
from app.domain.value_objects import Language

FRAME_BYTES = 3200  # 100 ms en 16 kHz mono 16 bits


class BenchTranscriber(Protocol):
    name: str

    async def transcribe(self, pcm16k: bytes, hotwords: list[str]) -> tuple[str, float]: ...


class SttStreamTranscriber:
    def __init__(
        self, stream: SttStreamPort, *, name: str = "whisperlive", language: Language = Language.FR,
        realtime: bool = False, timeout_s: float = 30.0,
    ) -> None:
        self.name = name
        self._stream = stream
        self._language = language
        self._realtime = realtime  # True : rythme réel (trames espacées de 100 ms)
        self._timeout_s = timeout_s

    async def transcribe(self, pcm16k: bytes, hotwords: list[str]) -> tuple[str, float]:
        session = await self._stream.open(language=self._language, hotwords=hotwords)
        textes: list[str] = []
        fini = asyncio.Event()
        t_fin: dict[str, float] = {}

        async def lire() -> None:
            async for ev in session.events():
                if isinstance(ev, SttFinal) and ev.text.strip():
                    textes.append(ev.text.strip())
                    t_fin["t"] = time.perf_counter()
                    if "fin_audio" in t_fin:
                        fini.set()

        lecteur = asyncio.create_task(lire())
        try:
            for i in range(0, len(pcm16k), FRAME_BYTES):
                await session.send_audio(pcm16k[i : i + FRAME_BYTES])
                if self._realtime:
                    await asyncio.sleep(0.1)
            t_fin["fin_audio"] = time.perf_counter()
            await session.end_turn()
            try:
                await asyncio.wait_for(fini.wait(), timeout=self._timeout_s)
            except asyncio.TimeoutError:
                pass
        finally:
            await session.close()
            lecteur.cancel()
            await asyncio.gather(lecteur, return_exceptions=True)
        duree = (t_fin.get("t", time.perf_counter()) - t_fin["fin_audio"]) * 1000
        return " ".join(textes), max(duree, 0.0)


class UtteranceTranscriber:
    """Transcription d'un bloc (Omni) : consigne du produit + lexique fusionné."""

    def __init__(
        self,
        transcriber: UtteranceTranscriberPort,
        form: FormDefinition,
        *,
        name: str = "omni",
        entries=None,
    ) -> None:
        self.name = name
        self._t = transcriber
        self._form = form
        # Lexique structuré (LEX-18.1) : seuls les domaines du formulaire, bornés en tokens.
        self._entries = entries

    async def transcribe(self, pcm16k: bytes, hotwords: list[str]) -> tuple[str, float]:
        if self._entries is not None:
            prompt = build_transcription_prompt(self._form, entries=self._entries)
        else:
            prompt = build_transcription_prompt(self._form, hotwords)
        debut = time.perf_counter()
        texte = await self._t.transcribe(pcm16k, prompt=prompt)
        return texte, (time.perf_counter() - debut) * 1000
