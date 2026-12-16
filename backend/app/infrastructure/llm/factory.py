"""Construction du client LLM auto-hébergé depuis la configuration (EPIC 12)."""

from __future__ import annotations

from functools import lru_cache

from app.infrastructure.config import Settings
from app.infrastructure.llm.openai_compat import OpenAICompatClient


def build_llm_client(settings: Settings) -> OpenAICompatClient:
    """Client OpenAI compatible vers llama-server, réglé par LLM_URL / LLM_API_KEY / délais.

    Le MÊME client pour tous (transcription, réponse, extraction, correction) : une connexion
    déjà ouverte par l'un sert aux autres."""
    return _client(
        settings.llm_url, settings.llm_api_key, settings.llm_model,
        settings.llm_timeout_seconds, settings.llm_connect_timeout_seconds,
    )


@lru_cache
def _client(
    url: str, api_key: str, model: str, timeout_s: float, connect_timeout_s: float
) -> OpenAICompatClient:
    return OpenAICompatClient(
        url, api_key=api_key or None, model=model,
        timeout_s=timeout_s, connect_timeout_s=connect_timeout_s,
    )
