"""API admin — webhook d'un compte (UI-16.5). Protégé par require_admin.

Le secret n'est renvoyé qu'à la création et à la régénération (`secret_en_clair`), jamais
ensuite. Le journal des livraisons ne contient aucune donnée clinique.
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.application.ports.repositories import (
    AccountRepo,
    AuditRepo,
    WebhookDeliveryRepo,
    WebhookEndpointRepo,
)
from app.application.webhooks.admin import WebhookAdmin
from app.application.webhooks.publisher import WebhookPublisher
from app.domain.entities import AuditEvent, WebhookDelivery, WebhookEndpoint
from app.domain.errors import ServiceUnavailableError
from app.domain.value_objects import WebhookMode
from app.interface import deps

router = APIRouter(
    prefix="/admin/api", tags=["Admin · Webhooks"], dependencies=[Depends(deps.require_admin)]
)


class WebhookIn(BaseModel):
    url: str
    events: list[str] = ["session.completed", "session.incomplete"]
    mode: WebhookMode = WebhookMode.LEGER
    actif: bool = True


class WebhookOut(BaseModel):
    url: str
    events: list[str]
    mode: WebhookMode
    actif: bool
    rotation_en_cours: bool  # un ancien secret est encore accepté
    cree_a: datetime
    secret_en_clair: str | None = None  # affiché UNE seule fois


class DeliveryOut(BaseModel):
    event_id: str
    event_type: str
    session_id: str | None
    statut: str
    tentatives: int
    derniere_erreur: str
    prochain_essai: datetime | None
    cree_a: datetime
    maj_a: datetime


def _out(e: WebhookEndpoint, secret: str | None = None) -> WebhookOut:
    return WebhookOut(
        url=e.url, events=e.events, mode=e.mode, actif=e.actif,
        rotation_en_cours=e.secret_precedent_chiffre is not None, cree_a=e.cree_a,
        secret_en_clair=secret,
    )


def _delivery_out(d: WebhookDelivery) -> DeliveryOut:
    return DeliveryOut(
        event_id=d.event_id, event_type=d.event_type, session_id=d.session_id,
        statut=d.statut.value, tentatives=d.tentatives, derniere_erreur=d.derniere_erreur,
        prochain_essai=d.prochain_essai, cree_a=d.cree_a, maj_a=d.maj_a,
    )


def webhook_admin(
    accounts: AccountRepo = Depends(deps.account_repo),
    endpoints: WebhookEndpointRepo = Depends(deps.webhook_endpoint_repo),
    deliveries: WebhookDeliveryRepo = Depends(deps.webhook_delivery_repo),
) -> WebhookAdmin:
    if not deps.webhooks_enabled():
        raise ServiceUnavailableError(
            "Webhooks désactivés : WEBHOOK_ENC_KEY manquante dans l'environnement."
        )
    publisher = WebhookPublisher(endpoints, deliveries, deps.webhook_queue())
    return WebhookAdmin(accounts, endpoints, deliveries, deps.secret_cipher(), publisher)


async def _journal(audit: AuditRepo, account_id: int, action: str, **details) -> None:
    """API-24.2 : trace d'une action de l'opérateur sur le webhook de la plateforme."""
    await audit.add(AuditEvent(account_id=account_id, action=action, acteur="admin", details=details))


@router.get("/accounts/{account_id}/webhook", response_model=WebhookOut | None)
async def obtenir_webhook(account_id: int, uc: WebhookAdmin = Depends(webhook_admin)):
    e = await uc.get(account_id)
    return _out(e) if e else None


@router.put("/accounts/{account_id}/webhook", response_model=WebhookOut)
async def configurer_webhook(
    account_id: int,
    body: WebhookIn,
    uc: WebhookAdmin = Depends(webhook_admin),
    audit: AuditRepo = Depends(deps.audit_repo),
):
    res = await uc.configure(
        account_id, url=body.url, events=body.events, mode=body.mode, actif=body.actif
    )
    # Hôte seulement : le chemin ou la requête de l'URL peuvent porter un jeton du client.
    await _journal(audit, account_id, "webhook.configured", hote=urlsplit(body.url).hostname,
                   events=body.events, mode=body.mode.value, actif=body.actif)
    return _out(res.endpoint, res.secret_en_clair)


@router.delete("/accounts/{account_id}/webhook", status_code=204)
async def supprimer_webhook(
    account_id: int,
    uc: WebhookAdmin = Depends(webhook_admin),
    audit: AuditRepo = Depends(deps.audit_repo),
):
    await uc.delete(account_id)
    await _journal(audit, account_id, "webhook.deleted")


@router.post("/accounts/{account_id}/webhook/secret", response_model=WebhookOut)
async def regenerer_secret(
    account_id: int,
    uc: WebhookAdmin = Depends(webhook_admin),
    audit: AuditRepo = Depends(deps.audit_repo),
):
    res = await uc.rotate_secret(account_id)
    await _journal(audit, account_id, "webhook.secret_rotated")
    return _out(res.endpoint, res.secret_en_clair)


@router.delete("/accounts/{account_id}/webhook/secret/previous", response_model=WebhookOut)
async def retirer_ancien_secret(
    account_id: int,
    uc: WebhookAdmin = Depends(webhook_admin),
    audit: AuditRepo = Depends(deps.audit_repo),
):
    e = await uc.retire_previous_secret(account_id)
    await _journal(audit, account_id, "webhook.previous_secret_retired")
    return _out(e)


@router.post("/accounts/{account_id}/webhook/test")
async def tester_webhook(account_id: int, uc: WebhookAdmin = Depends(webhook_admin)) -> dict:
    return {"event_id": await uc.send_test(account_id)}


@router.get("/accounts/{account_id}/webhook/deliveries", response_model=list[DeliveryOut])
async def journal_livraisons(
    account_id: int,
    limit: int = Query(50, ge=1, le=200),
    uc: WebhookAdmin = Depends(webhook_admin),
):
    return [_delivery_out(d) for d in await uc.deliveries(account_id, limit)]
