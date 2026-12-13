"""Fournisseurs de réponse de l'agent conversationnel (composant du sandwich, VOX-6.4).

L'agent du sandwich = la partie « dialogue » : à partir du tour utilisateur (texte issu
du STT), il produit la réplique de l'agent, **en streaming** (token par token) pour
alimenter le segmenteur → TTS sans attendre toute la réponse.

Implémentations :
- `ScriptedReply` : réponses figées (dev/test, sans LLM) ;
- `OllamaStreamingReply` : réponses générées en flux par un LLM texte (Ollama) ;
- `OpenAICompatStreamingReply` : réponses en flux depuis `llama-server` (Qwen3-Omni sur
  notre GPU, EPIC 12). Une panne du GPU remonte en `LlmUnavailableError` (LIVE-12.5).

Les deux agents LLM partagent la gestion de l'historique (`_HistoryReply`) : persona,
contexte glissant, amorce d'ouverture retirée de l'historique.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Protocol, runtime_checkable

from app.application.ports.llm import LlmError, LlmUnavailableError
from app.domain.value_objects import Language
from app.infrastructure.llm.openai_compat import OpenAICompatClient
from app.infrastructure.speech.prompts import amorce_ouverture, cadre_systeme

logger = logging.getLogger(__name__)


@runtime_checkable
class ReplyProvider(Protocol):
    """Génère, en flux, l'ouverture puis les répliques de l'agent.

    Peut aussi exposer `set_context(context: str)` (optionnel, détecté par getattr) :
    l'état courant du formulaire y est poussé comme message système GLISSANT.
    """

    def opening(self) -> AsyncIterator[str]: ...
    def reply(self, user_text: str, audio: bytes | None = None) -> AsyncIterator[str]: ...


@dataclass
class ScriptedReply:
    """Réponses scriptées déterministes (dev/test). `greeting` ouvre la conversation."""

    replies: list[str] = field(default_factory=list)
    greeting: str = "Bonjour, je vous écoute."

    def __post_init__(self) -> None:
        self._idx = 0

    def set_context(self, context: str) -> None:  # pas de LLM : contexte ignoré
        return

    async def opening(self) -> AsyncIterator[str]:
        yield self.greeting

    async def reply(self, user_text: str, audio: bytes | None = None) -> AsyncIterator[str]:
        if self._idx < len(self.replies):
            texte = self.replies[self._idx]
            self._idx += 1
        else:
            texte = "Très bien."
        yield texte


class _HistoryReply:
    """Historique de conversation commun aux agents LLM (persona + contexte glissant).

    Les sous-classes fournissent `_generate(messages)` : le flux de morceaux de texte.
    """

    persona: str
    language: Language

    def _init_history(self) -> None:
        self._messages: list[dict[str, Any]] = [
            {"role": "system", "content": cadre_systeme(self.persona, self.language)}
        ]
        self._ctx_idx: int | None = None  # index du message système glissant (contexte)

    def set_context(self, context: str) -> None:
        """État du formulaire → message système GLISSANT (remplacé, jamais empilé)."""
        msg = {"role": "system", "content": context}
        if self._ctx_idx is None:
            self._ctx_idx = 1  # juste après la persona
            self._messages.insert(self._ctx_idx, msg)
        else:
            self._messages[self._ctx_idx] = msg

    def _generate(self, messages: list[dict[str, Any]]) -> AsyncIterator[str]:
        raise NotImplementedError

    def _user_content(self, texte: str, audio: bytes | None) -> Any:
        """Contenu du message utilisateur. Les agents texte ignorent l'audio."""
        return texte

    async def _stream(self, consigne: str, audio: bytes | None = None) -> AsyncIterator[str]:
        message: dict[str, Any] = {"role": "user", "content": self._user_content(consigne, audio)}
        self._messages.append(message)
        morceaux: list[str] = []
        complet = False
        try:
            async for bout in self._generate(self._messages):
                morceaux.append(bout)
                yield bout
            complet = True
        finally:
            # L'audio ne sert qu'au tour courant : l'historique garde le texte seul (sinon
            # chaque requête renverrait tout l'audio de la session au GPU).
            message["content"] = consigne
            if morceaux:
                dit = "".join(morceaux)
                if not complet:
                    # VOX-22.5 : réplique coupée par le médecin. L'agent garde en mémoire ce
                    # qu'il avait commencé, pour ne pas le reprendre mot pour mot.
                    dit = dit.rstrip() + (
                        " … (interrompu par le médecin)"
                        if self.language is Language.FR
                        else " … (interrupted by the doctor)"
                    )
                self._messages.append({"role": "assistant", "content": dit})

    async def opening(self) -> AsyncIterator[str]:
        amorce = amorce_ouverture(self.language)
        try:
            async for bout in self._stream(amorce):
                yield bout
        finally:
            # L'amorce est une consigne interne : on la retire de l'historique.
            self._messages = [m for m in self._messages if m["content"] != amorce]

    async def reply(self, user_text: str, audio: bytes | None = None) -> AsyncIterator[str]:
        """Réplique au tour utilisateur. `audio` (PCM 16 kHz de la phrase) est joint à la
        requête par les agents qui écoutent (Omni, VOX-14.4) ; les autres l'ignorent."""
        async for bout in self._stream(user_text, audio):
            yield bout


@dataclass
class OllamaStreamingReply(_HistoryReply):
    """Agent conversationnel LLM en streaming (Ollama). Réutilise le client async."""

    host: str
    model: str
    persona: str
    language: Language
    api_key: str | None = None
    max_tokens: int = 120

    def __post_init__(self) -> None:
        from ollama import AsyncClient

        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else None
        self._client = AsyncClient(host=self.host, headers=headers)
        self._init_history()

    async def _generate(self, messages: list[dict[str, Any]]) -> AsyncIterator[str]:
        try:
            async for part in await self._client.chat(
                model=self.model,
                messages=messages,
                stream=True,
                options={"temperature": 0.6, "num_predict": self.max_tokens},
            ):
                bout = part.get("message", {}).get("content", "")
                if bout:
                    yield bout
        except Exception as exc:  # noqa: BLE001 — l'agent ne doit pas casser le relais live
            logger.warning("Agent LLM (%s) en échec : %s", self.model, exc)


@dataclass
class OpenAICompatStreamingReply(_HistoryReply):
    """Agent conversationnel en streaming via une API OpenAI (llama-server, EPIC 12).

    Le client HTTP est partagé entre sessions (une pile de connexions vers le GPU). Une
    panne (`LlmUnavailableError`) n'est PAS avalée : elle remonte au sandwich, qui la
    signale à l'orchestrateur (message parlé + session « incomplet », LIVE-12.5). Les
    autres erreurs (requête refusée) sont journalisées et le tour reste muet.
    """

    client: OpenAICompatClient
    persona: str
    language: Language
    model: str | None = None
    max_tokens: int = 1024
    temperature: float = 0.6
    # VOX-14.4 : joint l'audio de la phrase au message utilisateur (`input_audio`), pour
    # qu'Omni entende le ton, les hésitations et ce que la transcription a pu manquer.
    attach_audio: bool = False

    def __post_init__(self) -> None:
        self._init_history()

    def _user_content(self, texte: str, audio: bytes | None) -> Any:
        if not (self.attach_audio and audio):
            return texte
        from app.infrastructure.stt.omni_transcriber import audio_content_part

        return [{"type": "text", "text": texte}, audio_content_part(audio)]

    async def _generate(self, messages: list[dict[str, Any]]) -> AsyncIterator[str]:
        try:
            async for bout in self.client.stream_chat(
                messages,
                max_tokens=self.max_tokens,
                temperature=self.temperature,
                model=self.model,
            ):
                yield bout
        except LlmUnavailableError:
            raise
        except LlmError as exc:
            logger.warning("Agent LLM openai_compat en échec : %s", exc)
