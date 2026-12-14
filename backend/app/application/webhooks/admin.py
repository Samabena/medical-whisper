"""Administration du webhook d'un compte (UI-16.5).

- configurer l'URL (HTTPS), les événements et le mode ; le secret est généré à la création
  et affiché UNE seule fois ;
- régénérer le secret : l'ancien reste valide pendant la transition (deux signatures),
  puis il est retiré explicitement ;
- envoyer un `webhook.test`, consulter le journal des livraisons (sans donnée clinique).
"""

from __future__ import annotations

import secrets as _secrets
from dataclasses import dataclass, replace

from app.application.ports.repositories import (
    AccountRepo,
    WebhookDeliveryRepo,
    WebhookEndpointRepo,
)
from app.application.ports.security import SecretCipher
from app.application.webhooks.publisher import WebhookPublisher
from app.domain.entities import WebhookDelivery, WebhookEndpoint
from app.domain.errors import NotFoundError
from app.domain.value_objects import WebhookMode


def generate_secret() -> str:
    return "whsec_" + _secrets.token_urlsafe(32)


@dataclass(frozen=True)
class WebhookWithSecret:
    endpoint: WebhookEndpoint
    secret_en_clair: str | None  # présent seulement à la création / régénération


class WebhookAdmin:
    def __init__(
        self,
        accounts: AccountRepo,
        endpoints: WebhookEndpointRepo,
        deliveries: WebhookDeliveryRepo,
        cipher: SecretCipher,
        publisher: WebhookPublisher | None = None,
    ) -> None:
        self._accounts = accounts
        self._endpoints = endpoints
        self._deliveries = deliveries
        self._cipher = cipher
        self._publisher = publisher

    async def _compte(self, account_id: int) -> None:
        if await self._accounts.get(account_id) is None:
            raise NotFoundError(f"Compte {account_id} introuvable.")

    async def _webhook(self, account_id: int) -> WebhookEndpoint:
        await self._compte(account_id)
        e = await self._endpoints.get_for_account(account_id)
        if e is None:
            raise NotFoundError("Aucun webhook déclaré pour ce compte.")
        return e

    async def get(self, account_id: int) -> WebhookEndpoint | None:
        await self._compte(account_id)
        return await self._endpoints.get_for_account(account_id)

    async def configure(
        self, account_id: int, *, url: str, events: list[str], mode: WebhookMode, actif: bool = True
    ) -> WebhookWithSecret:
        """Crée (avec un secret neuf, rendu une fois) ou met à jour le webhook du compte."""
        await self._compte(account_id)
        existant = await self._endpoints.get_for_account(account_id)
        if existant is None:
            secret = generate_secret()
            nouveau = WebhookEndpoint(
                account_id=account_id, url=url, events=list(events), mode=mode, actif=actif,
                secret_chiffre=self._cipher.encrypt(secret, account_id),
            )
            return WebhookWithSecret(await self._endpoints.save(nouveau), secret)
        maj = WebhookEndpoint(  # reconstruit pour revalider les invariants (HTTPS, mode…)
            account_id=account_id, url=url, events=list(events), mode=mode, actif=actif,
            secret_chiffre=existant.secret_chiffre,
            secret_precedent_chiffre=existant.secret_precedent_chiffre,
            id=existant.id, cree_a=existant.cree_a,
        )
        return WebhookWithSecret(await self._endpoints.save(maj), None)

    async def rotate_secret(self, account_id: int) -> WebhookWithSecret:
        """Nouveau secret ; l'ancien reste valide jusqu'à `retire_previous_secret`."""
        e = await self._webhook(account_id)
        secret = generate_secret()
        maj = replace(e, secret_precedent_chiffre=e.secret_chiffre,
                      secret_chiffre=self._cipher.encrypt(secret, account_id))
        return WebhookWithSecret(await self._endpoints.save(maj), secret)

    async def retire_previous_secret(self, account_id: int) -> WebhookEndpoint:
        e = await self._webhook(account_id)
        return await self._endpoints.save(replace(e, secret_precedent_chiffre=None))

    async def delete(self, account_id: int) -> None:
        await self._webhook(account_id)
        await self._endpoints.delete_for_account(account_id)

    async def send_test(self, account_id: int) -> str:
        e = await self._webhook(account_id)
        if self._publisher is None:
            raise NotFoundError("Webhooks désactivés.")
        event_id = await self._publisher.publish(account_id, "webhook.test", statut="test", endpoint=e)
        if event_id is None:
            raise NotFoundError("Webhook inactif : activez-le avant le test.")
        return event_id

    async def deliveries(self, account_id: int, limit: int = 50) -> list[WebhookDelivery]:
        await self._compte(account_id)
        return await self._deliveries.list_for_account(account_id, limit)
