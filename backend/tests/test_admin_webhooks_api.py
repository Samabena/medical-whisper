"""UI-16.5 — API admin du webhook : configuration, secret affiché une fois, rotation, test, journal."""

from __future__ import annotations

import asyncio

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.application.webhooks.admin import WebhookAdmin
from app.application.webhooks.publisher import WebhookPublisher
from app.domain.entities import Account
from app.infrastructure.security.cipher import FernetSecretCipher
from app.infrastructure.webhooks.queue import InMemoryWebhookQueue
from app.interface import deps
from app.interface.api.admin_webhooks import webhook_admin
from app.interface.main import create_app
from tests.fakes import (
    InMemoryAccountRepo,
    InMemoryAuditRepo,
    InMemoryWebhookDeliveryRepo,
    InMemoryWebhookEndpointRepo,
)


def _client():
    accounts = InMemoryAccountRepo()
    compte = asyncio.run(accounts.add(Account(nom="Clinique", email_contact="c@ex.com")))
    endpoints, deliveries = InMemoryWebhookEndpointRepo(), InMemoryWebhookDeliveryRepo()
    cipher = FernetSecretCipher(Fernet.generate_key().decode())
    queue = InMemoryWebhookQueue()
    uc = WebhookAdmin(accounts, endpoints, deliveries, cipher,
                      WebhookPublisher(endpoints, deliveries, queue))
    app = create_app()
    app.dependency_overrides[deps.require_admin] = lambda: "admin@local"
    app.dependency_overrides[webhook_admin] = lambda: uc
    audit = InMemoryAuditRepo()
    app.dependency_overrides[deps.audit_repo] = lambda: audit
    return TestClient(app), compte.id, endpoints, cipher, queue


def test_creation_secret_affiche_une_seule_fois_et_chiffre():
    client, aid, endpoints, cipher, _ = _client()
    base = f"/admin/api/accounts/{aid}/webhook"
    assert client.get(base).json() is None
    r = client.put(base, json={"url": "https://plateforme.ci/hooks/vtf"})
    assert r.status_code == 200
    secret = r.json()["secret_en_clair"]
    assert secret.startswith("whsec_") and r.json()["mode"] == "leger"
    stocke = asyncio.run(endpoints.get_for_account(aid))
    assert stocke.secret_chiffre != secret and cipher.decrypt(stocke.secret_chiffre, aid) == secret
    # Ensuite le secret n'est plus jamais renvoyé, même en modifiant le webhook.
    assert client.get(base).json()["secret_en_clair"] is None
    maj = client.put(base, json={"url": "https://plateforme.ci/v2", "events": ["session.completed"]})
    assert maj.json()["secret_en_clair"] is None and maj.json()["url"].endswith("/v2")
    assert cipher.decrypt(asyncio.run(endpoints.get_for_account(aid)).secret_chiffre, aid) == secret


def test_validations():
    client, aid, *_ = _client()
    base = f"/admin/api/accounts/{aid}/webhook"
    assert client.put(base, json={"url": "http://pas-https.ci"}).status_code == 422
    r = client.put(base, json={"url": "https://p.ci", "events": ["form.updated"], "mode": "leger"})
    assert r.status_code == 422  # form.updated exige le mode complet
    assert client.put("/admin/api/accounts/999/webhook", json={"url": "https://p.ci"}).status_code == 404


def test_rotation_puis_retrait_de_l_ancien_secret():
    client, aid, endpoints, cipher, _ = _client()
    base = f"/admin/api/accounts/{aid}/webhook"
    s1 = client.put(base, json={"url": "https://p.ci"}).json()["secret_en_clair"]
    r = client.post(f"{base}/secret")
    s2 = r.json()["secret_en_clair"]
    assert s2 != s1 and r.json()["rotation_en_cours"] is True
    e = asyncio.run(endpoints.get_for_account(aid))
    assert cipher.decrypt(e.secret_precedent_chiffre, aid) == s1
    fin = client.delete(f"{base}/secret/previous")
    assert fin.json()["rotation_en_cours"] is False


def test_envoi_test_et_journal():
    client, aid, _, _, queue = _client()
    base = f"/admin/api/accounts/{aid}/webhook"
    assert client.post(f"{base}/test").status_code == 404  # pas encore de webhook
    client.put(base, json={"url": "https://p.ci"})
    event_id = client.post(f"{base}/test").json()["event_id"]
    assert len(queue) == 1
    (ligne,) = client.get(f"{base}/deliveries").json()
    assert ligne["event_id"] == event_id and ligne["event_type"] == "webhook.test"
    assert ligne["statut"] == "pending"
    assert client.delete(base).status_code == 204
    assert client.get(base).json() is None


def test_webhooks_desactives_sans_cle_de_chiffrement():
    app = create_app()
    app.dependency_overrides[deps.require_admin] = lambda: "admin@local"
    app.dependency_overrides[deps.account_repo] = lambda: InMemoryAccountRepo()
    app.dependency_overrides[deps.webhook_endpoint_repo] = lambda: InMemoryWebhookEndpointRepo()
    app.dependency_overrides[deps.webhook_delivery_repo] = lambda: InMemoryWebhookDeliveryRepo()
    r = TestClient(app).get("/admin/api/accounts/1/webhook")
    assert r.status_code == 503 and "WEBHOOK_ENC_KEY" in r.json()["detail"]
