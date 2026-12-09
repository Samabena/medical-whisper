"""Ports des webhooks sortants (EPIC 16) : envoi signé et file de livraison.

L'application décide QUOI envoyer et QUAND (événements, réessais) ; l'infrastructure sait
COMMENT (HTTP signé, file Redis). Aucune dépendance réseau ici.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class SendResult:
    """Issue d'un envoi : `ok` = réponse 2xx (accusé de réception de la plateforme)."""

    ok: bool
    status: int | None = None
    error: str = ""  # « HTTP 503 », « délai dépassé »… jamais le corps de la réponse


class WebhookSenderPort(Protocol):
    async def send(self, url: str, body: bytes, secrets: list[str], event_id: str) -> SendResult:
        """POST signé de `body` (JSON brut). `secrets[0]` = secret actif, puis l'ancien en rotation."""
        ...


@dataclass(frozen=True)
class QueuedEvent:
    """Événement en attente de livraison. `coalesce_key` : les envois de même clé se
    remplacent (seul le dernier état de `form.updated` d'une session est gardé)."""

    event_id: str
    account_id: int
    event_type: str
    body: bytes
    due_at: datetime
    attempt: int = 0
    coalesce_key: str | None = None


class WebhookQueuePort(Protocol):
    async def push(self, event: QueuedEvent) -> list[str]:
        """Programme l'événement ; rend les `event_id` remplacés (même `coalesce_key`)."""
        ...

    async def pop_due(self, now: datetime, limit: int = 20) -> list[QueuedEvent]:
        """Retire et rend les événements échus (au plus `limit`)."""
        ...
