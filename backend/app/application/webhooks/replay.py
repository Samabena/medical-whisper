"""Rejeu d'une livraison de webhook depuis le portail développeurs (API-24.3).

Le corps d'origine n'est jamais conservé (il peut contenir des données cliniques en mode
complet). Le rejeu émet donc un NOUVEL événement du même type, au format léger : identifiants
et statut seulement, avec `replay_of` = l'événement d'origine. La plateforme relit ensuite le
résultat avec `GET /v1/integration/sessions/{id}/result` (tant qu'il est conservé).
"""

from __future__ import annotations

from app.application.ports.repositories import SessionRepo, WebhookDeliveryRepo
from app.application.webhooks.publisher import WebhookPublisher
from app.domain.errors import NotFoundError, ValidationError
from app.domain.value_objects import SessionStatus

REJOUABLES = {"session.completed", "session.incomplete", "webhook.test"}


class ReplayDelivery:
    def __init__(
        self, deliveries: WebhookDeliveryRepo, sessions: SessionRepo, publisher: WebhookPublisher
    ) -> None:
        self._deliveries = deliveries
        self._sessions = sessions
        self._publisher = publisher

    async def execute(self, account_id: int, event_id: str, sandbox_only: bool = False) -> str:
        d = await self._deliveries.get_by_event_id(event_id)
        if d is None or d.account_id != account_id:
            raise NotFoundError("Livraison introuvable pour ce compte.")
        if d.event_type not in REJOUABLES:
            raise ValidationError(
                f"Les événements {d.event_type} ne se rejouent pas (ils portent l'état du "
                "formulaire) : relisez le résultat avec GET /v1/integration/sessions/{id}/result."
            )
        extra: dict = {"replay_of": event_id}
        if d.event_type == "webhook.test":
            nouveau = await self._publisher.publish(account_id, "webhook.test", statut="test", extra=extra)
        else:
            session = await self._sessions.get(d.session_id or "")
            if session is None or session.account_id != account_id:
                raise NotFoundError("Session de la livraison introuvable.")
            if sandbox_only and not session.sandbox:
                # SEC-25.3 : une clé de test ne relance pas les livraisons de production.
                raise NotFoundError("Livraison introuvable pour une clé de test.")
            if session.sandbox:
                extra["sandbox"] = True
            statut = {
                SessionStatus.COMPLETED: "termine", SessionStatus.UNVALIDATED: "non_valide",
            }.get(session.statut, "incomplet")
            nouveau = await self._publisher.publish(
                account_id, d.event_type, session_id=session.id, form_id=session.form_id,
                statut=statut, extra=extra,
            )
        if nouveau is None:
            raise ValidationError("Webhook absent ou désactivé pour cet événement : rien n'est parti.")
        return nouveau
