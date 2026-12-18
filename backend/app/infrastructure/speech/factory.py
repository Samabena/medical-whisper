"""Sélection de l'agent vocal selon la configuration.

C'est le point unique où l'on choisit l'implémentation : tout le reste de l'app ne
manipule que le port `SpeechAgentPort`. Architecture actuelle = **sandwich**
(`SPEECH_AGENT=sandwich`, composant STT + agent LLM + TTS) ; cible Qwen3 = **omni**
(`SPEECH_AGENT=omni`, Silero VAD + Qwen3-Omni + TTS, EPIC 14).
"""

from __future__ import annotations

from app.application.ports.speech_agent import SpeechAgentPort
from app.domain.value_objects import Language
from app.infrastructure.config import Settings


def _build_sandwich(settings: Settings) -> SpeechAgentPort:
    """Compose le sandwich v3 : STT (stt_backend) + agent (agent_backend) + TTS (tts_backend)."""
    from app.infrastructure.llm.factory import build_llm_client
    from app.infrastructure.speech.reply import (
        OllamaStreamingReply,
        OpenAICompatStreamingReply,
        ReplyProvider,
        ScriptedReply,
    )
    from app.infrastructure.speech.sandwich import SandwichSpeechAgent
    from app.infrastructure.stt.factory import build_stt_stream
    from app.infrastructure.tts.factory import build_tts

    # Client HTTP vers llama-server partagé par toutes les sessions (une pile de connexions).
    llm_client = build_llm_client(settings) if settings.agent_backend == "openai_compat" else None

    def reply_factory(persona: str, language: Language) -> ReplyProvider:
        if llm_client is not None:
            return OpenAICompatStreamingReply(
                client=llm_client,
                persona=persona,
                language=language,
                model=settings.llm_agent_model or None,
                max_tokens=settings.agent_max_tokens,
            )
        if settings.agent_backend == "ollama":
            return OllamaStreamingReply(
                host=settings.ollama_host,
                model=settings.llm_agent_model or settings.ollama_model,
                persona=persona,
                language=language,
                api_key=settings.ollama_api_key or None,
                max_tokens=settings.agent_max_tokens,
            )
        return ScriptedReply()

    return SandwichSpeechAgent(
        stt_stream=build_stt_stream(settings),
        tts=build_tts(settings),
        reply_factory=reply_factory,
        fillers=tuple(settings.fillers),
        filler_delay_ms=settings.filler_delay_ms,
        turn_hold_ms=settings.turn_hold_ms,
        echo_tail_s=settings.echo_guard_tail_s,
    )


def _build_omni(settings: Settings) -> SpeechAgentPort:
    """EPIC 14 : Silero VAD → Qwen3-Omni (transcription + réponse) → TTS.

    Un seul client HTTP vers llama-server, partagé par le transcripteur et les réponses."""
    from app.infrastructure.llm.factory import build_llm_client
    from app.infrastructure.speech.omni import OmniSpeechAgent
    from app.infrastructure.speech.reply import OpenAICompatStreamingReply, ReplyProvider
    from app.infrastructure.stt.lexicon import Lexicon, load_lexicon, merge_hotwords
    from app.infrastructure.stt.omni_transcriber import OmniTranscriber
    from app.infrastructure.tts.factory import build_tts
    from app.infrastructure.vad.silero import SileroVad

    client = build_llm_client(settings)
    lexique = load_lexicon(settings.stt_lexicon_dir) if settings.stt_lexicon_enabled else Lexicon()

    def terms(hotwords: list[str]) -> list[str]:
        # Même lexique que WhisperLive : formulaire prioritaire, lexique global borné.
        return merge_hotwords(hotwords, lexique, settings.stt_hotwords_max_words)

    def reply_factory(persona: str, language: Language) -> ReplyProvider:
        return OpenAICompatStreamingReply(
            client=client,
            persona=persona,
            language=language,
            model=settings.llm_agent_model or None,
            max_tokens=settings.agent_max_tokens,
            attach_audio=settings.omni_attach_audio,
        )

    return OmniSpeechAgent(
        vad=SileroVad(
            model_path=settings.vad_model_path,
            threshold=settings.vad_threshold,
            silence_ms=settings.vad_silence_ms,
            min_speech_ms=settings.vad_min_speech_ms,
            short_silence_ms=settings.vad_short_silence_ms,
            max_utterance_ms=settings.replay_turn_seconds * 1000 or 30_000,
        ),
        transcriber=OmniTranscriber(client, model=settings.llm_model or None),
        tts=build_tts(settings),
        reply_factory=reply_factory,
        input_rate=settings.audio_input_rate,
        silence_ms=settings.vad_silence_ms,
        spelling_silence_ms=settings.vad_spelling_silence_ms,
        terms=terms,
        keep_warm=client.keep_warm,
        fillers=tuple(settings.fillers),
        filler_delay_ms=settings.filler_delay_ms,
        turn_hold_ms=settings.turn_hold_ms,
        echo_tail_s=settings.echo_guard_tail_s,
    )


def build_speech_agent(settings: Settings) -> SpeechAgentPort:
    if settings.speech_agent == "sandwich":
        return _build_sandwich(settings)

    if settings.speech_agent == "omni":
        return _build_omni(settings)

    if settings.speech_agent == "llm":
        from app.infrastructure.speech.llm_agent import LlmSpeechAgent

        return LlmSpeechAgent(
            host=settings.ollama_host,
            model=settings.ollama_model,
            api_key=settings.ollama_api_key or None,
        )

    from app.infrastructure.speech.stub_agent import StubSpeechAgent

    return StubSpeechAgent()
