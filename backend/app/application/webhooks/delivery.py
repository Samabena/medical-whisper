"""Livraison des webhooks avec réessais (INT-16.3).

Une réponse 2xx vaut accusé de réception. Sinon, nouvelles tentatives espacées de
1 min, 5 min, 30 min, 2 h puis 12 h ; au-delà, la livraison est abandonnée et signalée
dans l'admin (journal `WebhookDelivery`, sans donnée clinique).

Les événements de même `coalesce_key` (le `form.updated` d'une session) se remplacent dans
la file : en cas d'échec, seul le dernier état est renvoyé, jamais chaque état intermédiaire.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta

from app.application.ports.repositories import WebhookDeliveryRepo, WebhookEndpointRepo
from app.application.ports.security import SecretCipher
from app.application.ports.webhooks import QueuedEvent, WebhookQueuePort, WebhookSenderPort
from app.domain.entities import WebhookDelivery
from app.domain.value_objects import DeliveryStatus

logger = logging.getLogger(__name__)

RETRY_DELAYS_S = (60, 300, 1800, 7200, 43200)  # 1 min, 5 min, 30 min, 2 h, 12 h


def next_retry_delay(failed_attempts: int) -> int | None:
    """Délai avant la tentative suivante après `failed_attempts` échecs ; None = abandon."""
    if 1 <= failed_attempts <= len(RETRY_DELAYS_S):
        return RETRY_DELAYS_S[failed_attempts - 1]
    return None


def attempts_within(retention_s: int) -> int:
    """Tentatives (envoi initial compris) dont le résultat est encore lisible après `retention_s`.

    En mode léger la plateforme lit le résultat via l'API après le webhook : une livraison plus
    tardive que la rétention pointe vers un résultat déjà effacé (SDK-16.6).
    """
    n, ecoule = 1, 0
    for delai in RETRY_DELAYS_S:
        ecoule += delai
        if ecoule > retention_s:
            break
        n += 1
    return n


class DeliverDueWebhooks:
    """Envoie les événements échus de la file et programme les réessais."""

    def __init__(
        self,
        queue: WebhookQueuePort,
        sender: WebhookSenderPort,
        endpoints: WebhookEndpointRepo,
        deliveries: WebhookDeliveryRepo,
        cipher: SecretCipher,
    ) -> None:
        self._queue = queue
        self._sender = sender
        self._endpoints = endpoints
        self._deliveries = deliveries
        self._cipher = cipher

    async def execute(self, now: datetime, limit: int = 20) -> int:
        """Traite au plus `limit` événements échus ; rend le nombre traité."""
        events = await self._queue.pop_due(now, limit)
        for event in events:
            try:
                await self._deliver(event, now)
            except Exception:  # noqa: BLE001 — un événement ne bloque pas les suivants
                logger.exception("Livraison webhook %s : erreur inattendue", event.event_id)
        return len(events)

    async def _journal(self, event: QueuedEvent) -> WebhookDelivery:
        d = await self._deliveries.get_by_event_id(event.event_id)
        if d is None:
            d = await self._deliveries.add(
                WebhookDelivery(
                    event_id=event.event_id, account_id=event.account_id, event_type=event.event_type
                )
            )
        return d

    async def _deliver(self, event: QueuedEvent, now: datetime) -> None:
        journal = await self._journal(event)
        endpoint = await self._endpoints.get_for_account(event.account_id)
        if endpoint is None or not endpoint.wants(event.event_type):
            await self._deliveries.update(
                replace(journal, statut=DeliveryStatus.ABANDONED, derniere_erreur="webhook désactivé",
                        prochain_essai=None, maj_a=now)
            )
            return
        secrets = [self._cipher.decrypt(endpoint.secret_chiffre, endpoint.account_id)]
        if endpoint.secret_precedent_chiffre:
            secrets.append(self._cipher.decrypt(endpoint.secret_precedent_chiffre, endpoint.account_id))

        result = await self._sender.send(endpoint.url, event.body, secrets, event.event_id)
        tentatives = event.attempt + 1
        if result.ok:
            await self._deliveries.update(
                replace(journal, statut=DeliveryStatus.DELIVERED, tentatives=tentatives,
                        derniere_erreur="", prochain_essai=None, maj_a=now)
            )
            return

        delai = next_retry_delay(tentatives)
        if delai is None:
            logger.warning("Webhook %s abandonné après %d tentatives", event.event_id, tentatives)
            await self._deliveries.update(
                replace(journal, statut=DeliveryStatus.ABANDONED, tentatives=tentatives,
                        derniere_erreur=result.error, prochain_essai=None, maj_a=now)
            )
            return
        due = now + timedelta(seconds=delai)
        remplaces = await self._queue.push(replace(event, attempt=tentatives, due_at=due))
        await mark_superseded(self._deliveries, remplaces, now)
        await self._deliveries.update(
            replace(journal, statut=DeliveryStatus.PENDING, tentatives=tentatives,
                    derniere_erreur=result.error, prochain_essai=due, maj_a=now)
        )


async def mark_superseded(deliveries: WebhookDeliveryRepo, event_ids: list[str], now: datetime) -> None:
    """Marque comme remplacées les livraisons évincées de la file par un état plus récent."""
    for event_id in event_ids:
        d = await deliveries.get_by_event_id(event_id)
        if d is not None and d.statut is DeliveryStatus.PENDING:
            await deliveries.update(
                replace(d, statut=DeliveryStatus.SUPERSEDED, prochain_essai=None, maj_a=now)
            )
