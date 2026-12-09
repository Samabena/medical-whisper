"""Sélection de l'adapter STT selon la configuration (dev stub / prod WhisperLive).

Point unique de choix : le reste de l'app ne manipule que `SttStreamPort`.
Bascule prod = `STT_BACKEND=whisperlive`.
"""

from __future__ import annotations

from app.application.ports.stt import SttStreamPort
from app.infrastructure.config import Settings


def build_stt_stream(settings: Settings) -> SttStreamPort:
    if settings.stt_backend == "whisperlive":
        from app.infrastructure.stt.lexicon import load_lexicon
        from app.infrastructure.stt.whisperlive import WhisperLiveStream

        # Lexique global (noms africains/ivoiriens + médical) : fusionné aux hotwords
        # du formulaire à chaque session, borné (fenêtre de prompt Whisper).
        lexicon = load_lexicon(settings.stt_lexicon_dir) if settings.stt_lexicon_enabled else None
        return WhisperLiveStream(
            url=settings.whisperlive_url,
            model=settings.whisper_model,
            input_rate=settings.audio_input_rate,
            min_final_confidence=settings.stt_final_min_confidence,
            lexicon=lexicon,
            max_hotwords=settings.stt_hotwords_max_words,
            initial_prompt=settings.stt_initial_prompt,
        )

    from app.infrastructure.stt.stub import StubSttStream

    return StubSttStream()
