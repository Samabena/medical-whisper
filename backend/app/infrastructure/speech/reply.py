"""Fournisseurs de réponse de l'agent conversationnel (composant du sandwich, VOX-6.4).

L'agent du sandwich = la partie « dialogue » : à partir du tour utilisateur (texte issu
du STT), il produit la réplique de l'agent, **en streaming** (token par token) pour
alimenter le segmenteur → TTS sans attendre toute la réponse.

Deux implémentations :
- `ScriptedReply` : réponses figées (dev/test, sans LLM) ;
- `OllamaStreamingReply` : réponses générées en flux par un LLM texte (Ollama), persona
  du formulaire, réponses courtes (une question à la fois).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import AsyncIterator, Protocol, runtime_checkable

from app.domain.value_objects import Language
from app.infrastructure.speech.prompts import amorce_ouverture, cadre_systeme

logger = logging.getLogger(__name__)


@runtime_checkable
class ReplyProvider(Protocol):
    """Génère, en flux, l'ouverture puis les répliques de l'agent.

    Peut aussi exposer `set_context(context: str)` (optionnel, détecté par getattr) :
    l'état courant du formulaire y est poussé comme message système GLISSANT.
    """

    def opening(self) -> AsyncIterator[str]: ...
    def reply(self, user_text: str) -> AsyncIterator[str]: ...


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

    async def reply(self, user_text: str) -> AsyncIterator[str]:
        if self._idx < len(self.replies):
            texte = self.replies[self._idx]
            self._idx += 1
        else:
            texte = "Très bien."
        yield texte


@dataclass
class OllamaStreamingReply:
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
        self._messages: list[dict[str, str]] = [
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

    async def _stream(self, consigne: str) -> AsyncIterator[str]:
        self._messages.append({"role": "user", "content": consigne})
        morceaux: list[str] = []
        try:
            async for part in await self._client.chat(
                model=self.model,
                messages=self._messages,
                stream=True,
                options={"temperature": 0.6, "num_predict": self.max_tokens},
            ):
                bout = part.get("message", {}).get("content", "")
                if bout:
                    morceaux.append(bout)
                    yield bout
        except Exception as exc:  # noqa: BLE001 — l'agent ne doit pas casser le relais live
            logger.warning("Agent LLM (%s) en échec : %s", self.model, exc)
            return
        self._messages.append({"role": "assistant", "content": "".join(morceaux)})

    async def opening(self) -> AsyncIterator[str]:
        amorce = amorce_ouverture(self.language)
        async for bout in self._stream(amorce):
            yield bout
        # L'amorce est une consigne interne : on la retire de l'historique.
        self._messages = [m for m in self._messages if m["content"] != amorce]

    async def reply(self, user_text: str) -> AsyncIterator[str]:
        async for bout in self._stream(user_text):
            yield bout
