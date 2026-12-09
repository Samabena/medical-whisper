"""Construction du client LLM auto-hébergé depuis la configuration (EPIC 12)."""

from __future__ import annotations

from app.infrastructure.config import Settings
from app.infrastructure.llm.openai_compat import OpenAICompatClient


def build_llm_client(settings: Settings) -> OpenAICompatClient:
    """Client OpenAI compatible vers llama-server, réglé par LLM_URL / LLM_API_KEY / délais."""
    return OpenAICompatClient(
        settings.llm_url,
        api_key=settings.llm_api_key or None,
        model=settings.llm_model,
        timeout_s=settings.llm_timeout_seconds,
        connect_timeout_s=settings.llm_connect_timeout_seconds,
    )
