"""Sélection de l'extracteur plat selon la configuration (dev null / ollama / openai_compat)."""

from __future__ import annotations

from app.application.ports.corrector import FormCorrectorPort
from app.application.ports.llm import FlatExtractorPort
from app.infrastructure.config import Settings


def build_corrector(settings: Settings) -> FormCorrectorPort | None:
    """Correcteur final (EPIC 15) ; None = récap direct, sans relecture."""
    if settings.corrector_backend == "openai_compat":
        from app.infrastructure.extraction.openai_corrector import OpenAICompatCorrector
        from app.infrastructure.llm.factory import build_llm_client

        return OpenAICompatCorrector(
            build_llm_client(settings), model=settings.llm_extractor_model or None
        )
    return None


def build_flat_extractor(settings: Settings) -> FlatExtractorPort:
    if settings.extractor_backend == "openai_compat":
        from app.infrastructure.extraction.openai_flat_extractor import OpenAICompatFlatExtractor
        from app.infrastructure.llm.factory import build_llm_client

        return OpenAICompatFlatExtractor(
            build_llm_client(settings), model=settings.llm_extractor_model or None
        )

    if settings.extractor_backend == "ollama":
        from app.infrastructure.extraction.ollama_flat_extractor import OllamaFlatExtractor

        return OllamaFlatExtractor(
            host=settings.ollama_host,
            model=settings.ollama_model,
            api_key=settings.ollama_api_key or None,
        )

    if settings.extractor_backend == "keyword":
        from app.infrastructure.extraction.keyword_extractor import KeywordFlatExtractor

        return KeywordFlatExtractor()

    from app.infrastructure.extraction.null_extractor import NullFlatExtractor

    return NullFlatExtractor()
