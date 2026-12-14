"""Portail développeurs (API-24.3) : ce qu'une plateforme gère elle-même, avec sa clé API.

- GET    /v1/portal/overview          → compte, quotas, consommation du jour, type de la clé.
- GET    /v1/portal/keys              → clés du compte (masquées).
- POST   /v1/portal/keys              → nouvelle clé SANDBOX (affichée une fois). Les clés de
                                         production restent créées par l'équipe Djeli.
- DELETE /v1/portal/keys/{id}         → révoque une clé sandbox (jamais celle en cours d'usage).
- GET    /v1/sessions                 → sessions récentes (métadonnées, jamais de contenu).
- GET    /v1/usage                    → consommation par jour (API-24.6).
- GET    /v1/webhook                  → configuration du webhook (sans secret).
- GET    /v1/webhook/deliveries       → journal des livraisons.
- POST   /v1/webhook/test             → envoie un `webhook.test`.
- POST   /v1/webhook/deliveries/{event_id}/replay → rejoue une livraison (format léger).
"""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.application.admin.api_keys import CreateApiKey, RevokeApiKey
from app.interface.api.public import hosting_info
from app.application.ports.repositories import (
    AccountRepo,
    ApiKeyRepo,
    AuditRepo,
    SessionRepo,
    WebhookDeliveryRepo,
    WebhookEndpointRepo,
)
from app.application.ports.security import KeyHasher
from app.application.webhooks.publisher import WebhookPublisher
from app.application.usage_report import debut_periode, usage_report
from app.application.webhooks.replay import ReplayDelivery
from app.domain.entities import Account, ApiKey, AuditEvent
from app.domain.errors import ForbiddenError, NotFoundError, ServiceUnavailableError
from app.infrastructure.config import Settings
from app.interface import deps

router = APIRouter(prefix="/v1", tags=["Portail développeurs"])


class NouvelleCleRequete(BaseModel):
    label: str = "Clé de test"


def _cle_out(k: ApiKey, courante: ApiKey | None = None) -> dict:
    return {
        "id": k.id, "label": k.label, "cle_masquee": f"{k.key_prefix}…", "sandbox": k.sandbox,
        "actif": k.actif, "cree_a": k.cree_a.isoformat(),
        "courante": courante is not None and k.id == courante.id,
    }


async def _journal(audit: AuditRepo, account_id: int, action: str, cible: str = "", **details) -> None:
    await audit.add(AuditEvent(account_id=account_id, action=action, acteur="api", cible=cible, details=details))


# --- Vue d'ensemble -------------------------------------------------------------
@router.get("/portal/overview")
async def vue_ensemble(
    account: Account = Depends(deps.current_account),
    cle: ApiKey = Depends(deps.current_api_key),
    sessions: SessionRepo = Depends(deps.session_repo),
    config: Settings = Depends(deps.settings),
) -> dict:
    now = datetime.now(tz=timezone.utc)
    minuit = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return {
        "compte": {"nom": account.nom, "langue": account.langue.value},
        "cle": _cle_out(cle, cle),
        "quotas": {
            "sessions_par_jour": account.quota_sessions_jour,
            "sessions_simultanees": account.max_sessions_simultanees,
            "sandbox_par_jour": config.sandbox_sessions_per_day,
        },
        "aujourd_hui": {
            "sessions": await sessions.count_created_since(account.id, minuit, sandbox=False),
            "sessions_sandbox": await sessions.count_created_since(account.id, minuit, sandbox=True),
            "ouvertes": await sessions.count_open(
                account.id, now, config.session_active_window_seconds, sandbox=False
            ),
        },
        "webhooks_disponibles": deps.webhooks_enabled(),
        "hebergement": hosting_info(config),  # OPS-25.2
    }


# --- Clés -------------------------------------------------------------------------
@router.get("/portal/keys")
async def lister_cles(
    account: Account = Depends(deps.current_account),
    cle: ApiKey = Depends(deps.current_api_key),
    keys: ApiKeyRepo = Depends(deps.apikey_repo),
) -> list[dict]:
    return [_cle_out(k, cle) for k in await keys.list_for_account(account.id)]


@router.post("/portal/keys", status_code=201)
async def creer_cle_sandbox(
    body: NouvelleCleRequete = NouvelleCleRequete(),
    account: Account = Depends(deps.current_account),
    accounts: AccountRepo = Depends(deps.account_repo),
    keys: ApiKeyRepo = Depends(deps.apikey_repo),
    hasher: KeyHasher = Depends(deps.key_hasher),
    audit: AuditRepo = Depends(deps.audit_repo),
) -> dict:
    res = await CreateApiKey(accounts, keys, hasher).execute(account.id, body.label, sandbox=True)
    await _journal(audit, account.id, "api_key.created", f"{res.key.key_prefix}…", sandbox=True)
    return {**_cle_out(res.key), "cle_en_clair": res.cle_claire}


@router.delete("/portal/keys/{key_id}")
async def revoquer_cle_sandbox(
    key_id: int,
    account: Account = Depends(deps.current_account),
    cle: ApiKey = Depends(deps.current_api_key),
    keys: ApiKeyRepo = Depends(deps.apikey_repo),
    audit: AuditRepo = Depends(deps.audit_repo),
) -> dict:
    cible = next((k for k in await keys.list_for_account(account.id) if k.id == key_id), None)
    if cible is None:
        raise NotFoundError("Clé introuvable pour ce compte.")
    if not cible.sandbox:
        raise ForbiddenError("Les clés de production se révoquent avec l'équipe Djeli.")
    if cible.id == cle.id:
        raise ForbiddenError("Impossible de révoquer la clé utilisée pour cette requête.")
    revoquee = await RevokeApiKey(keys).execute(account.id, key_id)
    await _journal(audit, account.id, "api_key.revoked", f"{revoquee.key_prefix}…", sandbox=True)
    return _cle_out(revoquee, cle)


# --- Consommation (API-24.6) ------------------------------------------------------------
@router.get("/usage")
async def consommation(
    days: int = Query(30, ge=1, le=90),
    account: Account = Depends(deps.current_account),
    sessions: SessionRepo = Depends(deps.session_repo),
) -> dict:
    """Sessions et minutes d'audio par jour (UTC). Suivi seulement : aucune facturation."""
    liste = await sessions.list_since(account.id, debut_periode(days))
    return usage_report(liste, days)


# --- Sessions récentes ---------------------------------------------------------------
@router.get("/sessions")
async def sessions_recentes(
    limit: int = Query(20, ge=1, le=100),
    account: Account = Depends(deps.current_account),
    sessions: SessionRepo = Depends(deps.session_repo),
) -> list[dict]:
    """Métadonnées seulement : jamais de valeur de formulaire ni de transcript."""
    return [
        {
            "session_id": s.id, "form_id": s.form_id, "statut": s.statut.value, "mode": s.mode.value,
            "voice": s.voice, "sandbox": s.sandbox, "cree_a": s.cree_a.isoformat(),
            "practitioner_id": s.practitioner_id, "epellations": s.nb_epellations,
            "corrections": s.nb_corrections,
            "audio_secondes": s.audio_secondes,
            "consentement": s.consentement_methode.value if s.consentement_methode else None,
            "terminee_a": s.terminee_a.isoformat() if s.terminee_a else None,
        }
        for s in await sessions.list_recent(account.id, limit)
    ]


# --- Webhook ---------------------------------------------------------------------------
def _publisher(
    endpoints: WebhookEndpointRepo = Depends(deps.webhook_endpoint_repo),
    deliveries: WebhookDeliveryRepo = Depends(deps.webhook_delivery_repo),
) -> WebhookPublisher:
    if not deps.webhooks_enabled():
        raise ServiceUnavailableError("Webhooks indisponibles sur ce serveur.")
    return WebhookPublisher(endpoints, deliveries, deps.webhook_queue())


@router.get("/webhook")
async def webhook(
    account: Account = Depends(deps.current_account),
    endpoints: WebhookEndpointRepo = Depends(deps.webhook_endpoint_repo),
) -> dict | None:
    e = await endpoints.get_for_account(account.id)
    if e is None:
        return None
    return {
        "url": e.url, "hote": urlsplit(e.url).hostname, "events": e.events, "mode": e.mode.value,
        "actif": e.actif, "rotation_en_cours": e.secret_precedent_chiffre is not None,
    }


@router.get("/webhook/deliveries")
async def livraisons(
    limit: int = Query(50, ge=1, le=200),
    account: Account = Depends(deps.current_account),
    deliveries: WebhookDeliveryRepo = Depends(deps.webhook_delivery_repo),
) -> list[dict]:
    return [
        {
            "event_id": d.event_id, "event_type": d.event_type, "session_id": d.session_id,
            "statut": d.statut.value, "tentatives": d.tentatives, "derniere_erreur": d.derniere_erreur,
            "prochain_essai": d.prochain_essai.isoformat() if d.prochain_essai else None,
            "cree_a": d.cree_a.isoformat(), "maj_a": d.maj_a.isoformat(),
        }
        for d in await deliveries.list_for_account(account.id, limit)
    ]


@router.post("/webhook/test", status_code=202)
async def tester_webhook(
    account: Account = Depends(deps.current_account),
    publisher: WebhookPublisher = Depends(_publisher),
    audit: AuditRepo = Depends(deps.audit_repo),
) -> dict:
    event_id = await publisher.publish(account.id, "webhook.test", statut="test")
    if event_id is None:
        raise NotFoundError("Aucun webhook actif : demandez sa configuration à l'équipe Djeli.")
    await _journal(audit, account.id, "webhook.tested", event_id)
    return {"event_id": event_id}


@router.post("/webhook/deliveries/{event_id}/replay", status_code=202)
async def rejouer(
    event_id: str,
    account: Account = Depends(deps.current_account),
    cle: ApiKey = Depends(deps.current_api_key),
    deliveries: WebhookDeliveryRepo = Depends(deps.webhook_delivery_repo),
    sessions: SessionRepo = Depends(deps.session_repo),
    publisher: WebhookPublisher = Depends(_publisher),
    audit: AuditRepo = Depends(deps.audit_repo),
) -> dict:
    nouveau = await ReplayDelivery(deliveries, sessions, publisher).execute(
        account.id, event_id, sandbox_only=cle.sandbox
    )
    await _journal(audit, account.id, "webhook.replayed", nouveau, replay_of=event_id)
    return {"event_id": nouveau, "replay_of": event_id}
