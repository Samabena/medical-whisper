"""SEC-25.3 — Correctifs de la revue de sécurité avant pentest."""

from __future__ import annotations

import asyncio

from app.application.webhooks.publisher import WebhookPublisher
from app.domain.value_objects import SessionStatus
from app.infrastructure.security.admin_tokens import JwtAdminTokenService
from app.infrastructure.security.jwt_tokens import JwtTokenService
from app.infrastructure.webhooks.sender import HttpxWebhookSender, adresse_interdite, cible_refusee
from app.interface import deps
from tests.test_developer_portal import _portail

SECRET = "x" * 40


def _cle_sandbox(client, auth) -> dict:
    return {"X-API-Key": client.post("/v1/portal/keys", headers=auth).json()["cle_en_clair"]}


def test_cle_de_test_ne_lit_aucun_dossier_reel():
    s, client, auth = _portail()
    sbx = _cle_sandbox(client, auth)
    prod = client.post("/v1/integration/sessions", json={"form_id": "consult"}, headers=auth).json()["session_id"]
    test = client.post("/v1/integration/sessions", json={"form_id": "consult"}, headers=sbx).json()["session_id"]
    for sid in (prod, test):
        asyncio.run(s.results.save(sid, {"statut": "termine", "formulaire": {}}))

    assert client.get(f"/v1/integration/sessions/{prod}/result", headers=sbx).status_code == 404
    assert client.get(f"/v1/integration/sessions/{prod}/result?format=fhir", headers=sbx).status_code == 404
    assert client.get(f"/v1/integration/sessions/{test}/result", headers=sbx).status_code == 200
    # La clé de production lit tout le compte.
    assert client.get(f"/v1/integration/sessions/{prod}/result", headers=auth).status_code == 200
    assert client.get(f"/v1/integration/sessions/{test}/result", headers=auth).status_code == 200


def test_cle_de_test_ne_rejoue_pas_la_production(monkeypatch):
    s, client, auth = _portail(webhook=True)
    monkeypatch.setattr(deps, "webhooks_enabled", lambda: True)
    monkeypatch.setattr(deps, "webhook_queue", lambda: s.queue)
    sbx = _cle_sandbox(client, auth)
    sid = client.post("/v1/integration/sessions", json={"form_id": "consult"}, headers=auth).json()["session_id"]
    asyncio.run(s.sessions.get(sid)).statut = SessionStatus.COMPLETED
    pub = WebhookPublisher(s.endpoints, s.deliveries, s.queue)
    origine = asyncio.run(pub.publish(s.account.id, "session.completed", session_id=sid,
                                      form_id="consult", statut="termine"))
    assert client.post(f"/v1/webhook/deliveries/{origine}/replay", headers=sbx).status_code == 404
    assert client.post(f"/v1/webhook/deliveries/{origine}/replay", headers=auth).status_code == 202


def test_metrics_et_connexion_admin_limitee(client):
    assert client.get("/metrics").status_code == 401
    client.app.state.login_limiter._limit = 2
    codes = [client.post("/admin/api/login", json={"password": "mauvais"}).status_code for _ in range(3)]
    assert codes == [401, 401, 429]


def test_jeton_admin_refuse_comme_jeton_de_session():
    admin, _ = JwtAdminTokenService(SECRET).issue_pair("admin@local")
    try:
        JwtTokenService(SECRET).verify(admin)
    except Exception as exc:  # noqa: BLE001
        assert type(exc).__name__ == "UnauthorizedError"
    else:
        raise AssertionError("jeton Admin accepté comme jeton de session")


def test_adresses_de_webhook_interdites():
    for ip in ("127.0.0.1", "::1", "169.254.169.254", "0.0.0.0", "::ffff:127.0.0.1", "fe80::1"):
        assert adresse_interdite(ip), ip
    internes = ("10.0.0.5", "192.168.1.10", "172.18.0.3", "100.101.102.103", "fd00::1")
    for ip in internes:  # réseau Docker, Tailscale… : refusés en SaaS
        assert adresse_interdite(ip), ip
        assert not adresse_interdite(ip, reseaux_prives=True), ip  # permis en on-premise
    assert not adresse_interdite("41.66.12.3")
    for ip in ("127.0.0.1", "169.254.169.254"):  # jamais, même en on-premise
        assert adresse_interdite(ip, reseaux_prives=True), ip


def test_webhook_vers_metadonnees_cloud_jamais_envoye():
    async def resolveur(hote: str) -> list[str]:
        return {"piege.example": ["169.254.169.254"], "ok.example": ["41.66.12.3"]}[hote]

    assert asyncio.run(cible_refusee("https://piege.example/h", resolveur))
    assert asyncio.run(cible_refusee("https://127.0.0.1/h", resolveur))
    assert asyncio.run(cible_refusee("https://ok.example/h", resolveur)) is None

    envoye = []

    class Transport:
        async def handle_async_request(self, request):  # pragma: no cover - ne doit pas servir
            envoye.append(request)

    sender = HttpxWebhookSender(transport=Transport(), resolver=resolveur)
    res = asyncio.run(sender.send("https://piege.example/h", b"{}", ["s"], "evt"))
    assert not res.ok and "interdite" in res.error and envoye == []
