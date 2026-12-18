"""API-24.3 — Portail développeurs : clés sandbox, sessions récentes, webhooks (journal, rejeu)."""

from __future__ import annotations

import asyncio
import json


from app.application.admin.api_keys import CreateApiKey
from app.domain.entities import WebhookEndpoint
from app.domain.value_objects import SessionStatus, WebhookMode
from app.infrastructure.security.hashing import Sha256KeyHasher
from app.infrastructure.webhooks.queue import InMemoryWebhookQueue
from app.interface import deps
from tests.fakes import InMemoryWebhookDeliveryRepo, InMemoryWebhookEndpointRepo
from tests.test_integration_api import _client, _seed


def _portail(webhook: bool = False):
    s = _seed()
    client = _client(s)
    app = client.app
    app.dependency_overrides[deps.key_hasher] = lambda: Sha256KeyHasher()
    s.endpoints, s.deliveries = InMemoryWebhookEndpointRepo(), InMemoryWebhookDeliveryRepo()
    s.queue = InMemoryWebhookQueue()
    app.dependency_overrides[deps.webhook_endpoint_repo] = lambda: s.endpoints
    app.dependency_overrides[deps.webhook_delivery_repo] = lambda: s.deliveries
    if webhook:
        asyncio.run(s.endpoints.save(WebhookEndpoint(
            account_id=s.account.id, url="https://plateforme.example/hooks?t=secret",
            events=["session.completed", "session.incomplete"], mode=WebhookMode.LEGER,
            secret_chiffre="x",
        )))
    return s, client, {"X-API-Key": s.cle}


def test_cle_sandbox_en_libre_service():
    s, client, auth = _portail()
    r = client.post("/v1/portal/keys", json={"label": "Tests CI"}, headers=auth)
    assert r.status_code == 201
    cle = r.json()
    assert cle["sandbox"] is True and cle["cle_en_clair"].startswith("sbx_")
    liste = client.get("/v1/portal/keys", headers=auth).json()
    assert {k["sandbox"] for k in liste} == {True, False}
    assert all("cle_en_clair" not in k for k in liste)
    assert [k["courante"] for k in liste if not k["sandbox"]] == [True]

    # La clé sandbox ouvre des sessions marquées sandbox, hors quotas de production.
    s.account.quota_sessions_jour = 0
    sbx = {"X-API-Key": cle["cle_en_clair"]}
    r = client.post("/v1/integration/sessions", json={"form_id": "consult"}, headers=sbx)
    assert r.status_code == 201 and r.json()["sandbox"] is True
    assert asyncio.run(s.sessions.get(r.json()["session_id"])).sandbox is True
    assert client.post("/v1/integration/sessions", json={"form_id": "consult"}, headers=auth).status_code == 429


def test_revocation_limitee_aux_cles_sandbox():
    s, client, auth = _portail()
    prod_id = client.get("/v1/portal/keys", headers=auth).json()[0]["id"]
    assert client.delete(f"/v1/portal/keys/{prod_id}", headers=auth).status_code == 403
    sbx = client.post("/v1/portal/keys", headers=auth).json()
    sbx_auth = {"X-API-Key": sbx["cle_en_clair"]}
    # Une clé sandbox ne se révoque pas elle-même…
    assert client.delete(f"/v1/portal/keys/{sbx['id']}", headers=sbx_auth).status_code == 403
    # … mais la clé de production peut la révoquer.
    r = client.delete(f"/v1/portal/keys/{sbx['id']}", headers=auth)
    assert r.status_code == 200 and r.json()["actif"] is False
    assert client.get("/v1/portal/keys", headers=sbx_auth).status_code == 401
    actions = [e["action"] for e in client.get("/v1/audit", headers=auth).json()["events"]]
    assert actions[:2] == ["api_key.revoked", "api_key.created"]


def test_plafond_sandbox():
    s, client, auth = _portail()
    client.app.dependency_overrides[deps.settings] = lambda: _settings(sandbox_sessions_per_day=1)
    sbx = {"X-API-Key": client.post("/v1/portal/keys", headers=auth).json()["cle_en_clair"]}
    assert client.post("/v1/integration/sessions", json={"form_id": "consult"}, headers=sbx).status_code == 201
    r = client.post("/v1/integration/sessions", json={"form_id": "consult"}, headers=sbx)
    assert r.status_code == 429 and "sandbox" in r.text


def _settings(**kw):
    from app.infrastructure.config import get_settings

    return get_settings().model_copy(update=kw)


def test_vue_ensemble_et_sessions_recentes():
    s, client, auth = _portail()
    for mode in ("guide", "dictee"):
        client.post("/v1/integration/sessions", json={"form_id": "consult", "mode": mode}, headers=auth)
    vue = client.get("/v1/portal/overview", headers=auth).json()
    assert vue["aujourd_hui"]["sessions"] == 2 and vue["cle"]["sandbox"] is False
    sessions = client.get("/v1/sessions?limit=5", headers=auth).json()
    assert [x["mode"] for x in sessions] == ["dictee", "guide"]
    assert set(sessions[0]) >= {"session_id", "statut", "voice", "sandbox", "cree_a"}


def test_journal_et_rejeu_des_livraisons(monkeypatch):
    s, client, auth = _portail(webhook=True)
    monkeypatch.setattr(deps, "webhooks_enabled", lambda: True)
    monkeypatch.setattr(deps, "webhook_queue", lambda: s.queue)
    assert client.get("/v1/webhook", headers=auth).json()["hote"] == "plateforme.example"

    # Une session se termine : sa livraison apparaît au journal.
    sid = client.post("/v1/integration/sessions", json={"form_id": "consult"}, headers=auth).json()["session_id"]
    session = asyncio.run(s.sessions.get(sid))
    session.statut = SessionStatus.COMPLETED
    from app.application.webhooks.publisher import WebhookPublisher

    pub = WebhookPublisher(s.endpoints, s.deliveries, s.queue)
    origine = asyncio.run(pub.publish(s.account.id, "session.completed", session_id=sid,
                                      form_id="consult", statut="termine"))
    journal = client.get("/v1/webhook/deliveries", headers=auth).json()
    assert journal[0]["event_id"] == origine

    r = client.post(f"/v1/webhook/deliveries/{origine}/replay", headers=auth)
    assert r.status_code == 202 and r.json()["replay_of"] == origine
    nouveau = r.json()["event_id"]
    corps = next(json.loads(e.body) for e in asyncio.run(s.queue.pop_due(_loin(), 10))
                 if e.event_id == nouveau)
    assert corps["type"] == "session.completed" and corps["statut"] == "termine"
    assert corps["replay_of"] == origine and "data" not in corps

    # Session complète mais jamais validée : le rejeu garde ce statut.
    session.statut = SessionStatus.UNVALIDATED
    origine = asyncio.run(pub.publish(s.account.id, "session.incomplete", session_id=sid,
                                      form_id="consult", statut="non_valide"))
    nouveau = client.post(f"/v1/webhook/deliveries/{origine}/replay", headers=auth).json()["event_id"]
    corps = next(json.loads(e.body) for e in asyncio.run(s.queue.pop_due(_loin(), 10))
                 if e.event_id == nouveau)
    assert corps["type"] == "session.incomplete" and corps["statut"] == "non_valide"

    assert client.post("/v1/webhook/deliveries/evt_inconnu/replay", headers=auth).status_code == 404


def test_rejeu_refuse_pour_un_autre_compte(monkeypatch):
    s, client, auth = _portail(webhook=True)
    monkeypatch.setattr(deps, "webhooks_enabled", lambda: True)
    monkeypatch.setattr(deps, "webhook_queue", lambda: s.queue)
    from app.domain.entities import WebhookDelivery

    asyncio.run(s.deliveries.add(WebhookDelivery(event_id="evt_autre", account_id=999,
                                                 event_type="webhook.test")))
    assert client.post("/v1/webhook/deliveries/evt_autre/replay", headers=auth).status_code == 404


def test_sandbox_marque_dans_le_webhook():
    from app.application.webhooks.publisher import WebhookPublisher

    endpoints, deliveries, queue = InMemoryWebhookEndpointRepo(), InMemoryWebhookDeliveryRepo(), InMemoryWebhookQueue()
    asyncio.run(endpoints.save(WebhookEndpoint(
        account_id=1, url="https://x.example/h", events=["session.completed"],
        mode=WebhookMode.LEGER, secret_chiffre="x")))
    pub = WebhookPublisher(endpoints, deliveries, queue)
    asyncio.run(pub.session_finished("s1", 1, "f", "termine", {}, [], sandbox=True))
    corps = json.loads(asyncio.run(queue.pop_due(_loin(), 10))[0].body)
    assert corps["sandbox"] is True


def test_portail_dans_la_specification_publique():
    _, client, _ = _portail()
    chemins = set(client.get("/v1/openapi.json").json()["paths"])
    assert {"/v1/portal/keys", "/v1/sessions", "/v1/webhook/deliveries/{event_id}/replay"} <= chemins


def _loin():
    from datetime import datetime, timedelta, timezone

    return datetime.now(tz=timezone.utc) + timedelta(days=1)


def test_cle_sandbox_cree_par_cas_d_usage():
    from tests.fakes import InMemoryAccountRepo, InMemoryApiKeyRepo
    from app.domain.entities import Account

    accounts, keys = InMemoryAccountRepo(), InMemoryApiKeyRepo()
    compte = asyncio.run(accounts.add(Account(nom="A", email_contact="a@ex.com")))
    res = asyncio.run(CreateApiKey(accounts, keys, Sha256KeyHasher()).execute(compte.id, sandbox=True))
    assert res.key.sandbox and res.key.key_prefix.startswith("sbx_")
