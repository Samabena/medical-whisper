"""Publication des événements webhook (INT-16.4) : implémente SessionEventsPort.

Corps JSON selon le mode du compte :
- LÉGER (défaut) : `event_id`, `type`, `created_at`, `session_id`, `form_id`, `statut`.
  Aucune donnée clinique : la plateforme récupère le résultat avec
  `GET /v1/integration/sessions/{id}/result` et sa clé d'API.
- COMPLET : en plus, `data` (champs modifiés, ou formulaire final + corrections).

`form.updated` n'existe qu'en mode complet (contrôlé par `WebhookEndpoint`). Chaque événement
porte un `event_id` unique (dédoublonnage côté plateforme) ; les `form.updated` d'une même
session se remplacent dans la file (seul le dernier état part en cas d'échec).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Callable
from uuid import uuid4

from app.application.ports.repositories import WebhookDeliveryRepo, WebhookEndpointRepo
from app.application.ports.webhooks import QueuedEvent, WebhookQueuePort
from app.application.webhooks.delivery import mark_superseded
from app.domain.entities import WebhookDelivery, WebhookEndpoint
from app.domain.value_objects import WebhookMode

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


def new_event_id() -> str:
    return f"evt_{uuid4().hex}"


class WebhookPublisher:
    def __init__(
        self,
        endpoints: WebhookEndpointRepo,
        deliveries: WebhookDeliveryRepo,
        queue: WebhookQueuePort,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._endpoints = endpoints
        self._deliveries = deliveries
        self._queue = queue
        self._clock = clock

    async def publish(
        self,
        account_id: int,
        event_type: str,
        *,
        session_id: str | None = None,
        form_id: str | None = None,
        statut: str | None = None,
        data: dict | None = None,
        coalesce_key: str | None = None,
        endpoint: WebhookEndpoint | None = None,
        extra: dict | None = None,
    ) -> str | None:
        """Met l'événement en file ; rend son `event_id`, ou None si le compte n'en veut pas."""
        endpoint = endpoint or await self._endpoints.get_for_account(account_id)
        if endpoint is None or not endpoint.wants(event_type):
            return None
        now = self._clock()
        event_id = new_event_id()
        corps: dict = {"event_id": event_id, "type": event_type, "created_at": now.isoformat()}
        for cle, valeur in (("session_id", session_id), ("form_id", form_id), ("statut", statut)):
            if valeur is not None:
                corps[cle] = valeur
        corps.update(extra or {})  # ex. sandbox, replay_of (jamais de donnée clinique)
        if endpoint.mode is WebhookMode.COMPLET and data is not None:
            corps["data"] = data
        body = json.dumps(corps, ensure_ascii=False, separators=(",", ":"), default=str).encode()

        await self._deliveries.add(
            WebhookDelivery(event_id=event_id, account_id=account_id, event_type=event_type,
                            session_id=session_id, prochain_essai=now, cree_a=now, maj_a=now)
        )
        remplaces = await self._queue.push(
            QueuedEvent(event_id=event_id, account_id=account_id, event_type=event_type,
                        body=body, due_at=now, coalesce_key=coalesce_key)
        )
        await mark_superseded(self._deliveries, remplaces, now)
        return event_id

    # --- SessionEventsPort ----------------------------------------------------
    async def form_updated(
        self, session_id: str, account_id: int, form_id: str, changes: dict, seq: int,
        sandbox: bool = False,
    ) -> None:
        if not changes:
            return
        await self.publish(
            account_id, "form.updated", session_id=session_id, form_id=form_id,
            data={"seq": seq, "champs": changes}, coalesce_key=f"{session_id}:form.updated",
            extra={"sandbox": True} if sandbox else None,
        )

    async def session_finished(
        self,
        session_id: str,
        account_id: int,
        form_id: str,
        statut: str,
        form: dict,
        corrections: list[dict],
        sandbox: bool = False,
    ) -> None:
        type_ = "session.completed" if statut == "termine" else "session.incomplete"
        await self.publish(
            account_id, type_, session_id=session_id, form_id=form_id, statut=statut,
            data={"formulaire": form, "corrections": corrections},
            extra={"sandbox": True} if sandbox else None,
        )

    async def send_test(self, account_id: int) -> str | None:
        """Événement `webhook.test` (bouton de l'admin) : jamais de donnée clinique."""
        return await self.publish(account_id, "webhook.test", statut="test")
