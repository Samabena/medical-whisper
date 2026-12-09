"""Transcription d'une phrase par Qwen3-Omni via llama-server (BENCH-13.3, VOX-14.3).

Implémente `UtteranceTranscriberPort` : l'audio de la phrase (PCM 16 kHz mono) est emballé en
WAV, encodé en base64 et joint au message utilisateur (`input_audio`, API OpenAI) avec la
consigne de transcription (lexique inclus, cf. `build_transcription_prompt`).
Température 0 : la transcription doit être reproductible.
"""

from __future__ import annotations

import base64
import io
import wave
from typing import Any

from app.infrastructure.llm.openai_compat import OpenAICompatClient

SAMPLE_RATE = 16_000


def pcm16_to_wav(pcm16k: bytes, rate: int = SAMPLE_RATE) -> bytes:
    """Emballe du PCM s16le mono dans un conteneur WAV."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm16k)
    return buf.getvalue()


def audio_content_part(pcm16k: bytes) -> dict[str, Any]:
    """Partie de message OpenAI `input_audio` (WAV base64) pour l'audio d'une phrase."""
    data = base64.b64encode(pcm16_to_wav(pcm16k)).decode("ascii")
    return {"type": "input_audio", "input_audio": {"data": data, "format": "wav"}}


class OmniTranscriber:
    def __init__(
        self, client: OpenAICompatClient, *, model: str | None = None, max_tokens: int = 512
    ) -> None:
        self._client = client
        self._model = model
        self._max_tokens = max_tokens

    async def transcribe(self, pcm16k: bytes, *, prompt: str) -> str:
        if not pcm16k:
            return ""
        texte = await self._client.chat(
            [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": prompt}, audio_content_part(pcm16k)],
                }
            ],
            temperature=0.0,
            max_tokens=self._max_tokens,
            model=self._model,
        )
        return " ".join(texte.split())
