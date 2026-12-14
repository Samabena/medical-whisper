"""API-24.2 — Isolation par plateforme : quotas, clé de chiffrement par compte, journal d'audit."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet

from app.application.integration.start_session import StartLiveSession
from app.domain.entities import Account, AuditEvent, FormDefinition, FormField, LiveSession
from app.domain.errors import QuotaExceededError
from app.domain.value_objects import FieldType, SessionStatus
from app.infrastructure.security.cipher import FernetSecretCipher
from tests.fakes import (
    InMemoryAccountRepo,
    InMemoryAuditRepo,
    InMemoryFormRepo,
    InMemorySessionRepo,
)
from tests.test_integration_api import _client, _seed


class _Jetons:
    def mint(self, session_id, ttl):
        from types import SimpleNamespace

        return SimpleNamespace(token=f"jeton-{session_id}", expires_at=datetime.now(tz=timezone.utc))


def _monde(**quotas):
    accounts, forms, sessions, audit = (
        InMemoryAccountRepo(), InMemoryFormRepo(), InMemorySessionRepo(), InMemoryAuditRepo()
    )

    async def go():
        compte = await accounts.add(Account(nom="Clinique", email_contact="c@ex.com", **quotas))
        await forms.add(FormDefinition(account_id=compte.id, form_id="f", titre="F",
                                       fields=[FormField("nom", "Nom", FieldType.STRING)]))
        return compte

    compte = asyncio.run(go())
    uc = StartLiveSession(forms, sessions, _Jetons(), 300, audit=audit, active_window_s=3600)
    return uc, compte, sessions, audit


# --- Quotas -------------------------------------------------------------------
def test_quota_journalier():
    uc, compte, _, audit = _monde(quota_sessions_jour=2)
    asyncio.run(uc.execute(compte, "f"))
    asyncio.run(uc.execute(compte, "f"))
    with pytest.raises(QuotaExceededError, match="journalier"):
        asyncio.run(uc.execute(compte, "f"))
    actions = [e.action for e in asyncio.run(audit.list_for_account(compte.id))]
    assert actions == ["session.refused", "session.created", "session.created"]


def test_quota_journalier_ignore_les_sessions_de_la_veille():
    uc, compte, sessions, _ = _monde(quota_sessions_jour=1)
    hier = datetime.now(tz=timezone.utc) - timedelta(days=1, hours=1)
    asyncio.run(sessions.add(LiveSession(account_id=compte.id, form_id="f", cree_a=hier,
                                         statut=SessionStatus.COMPLETED)))
    asyncio.run(uc.execute(compte, "f"))  # ne lève pas


def test_sessions_simultanees():
    uc, compte, sessions, _ = _monde(max_sessions_simultanees=1)
    res = asyncio.run(uc.execute(compte, "f"))
    with pytest.raises(QuotaExceededError, match="simultan|même temps"):
        asyncio.run(uc.execute(compte, "f"))
    # La session se termine : la place se libère.
    s = asyncio.run(sessions.get(res.session_id))
    s.statut = SessionStatus.COMPLETED
    asyncio.run(uc.execute(compte, "f"))


def test_session_active_plantee_ne_bloque_pas_indefiniment():
    uc, compte, sessions, _ = _monde(max_sessions_simultanees=1)
    vieille = datetime.now(tz=timezone.utc) - timedelta(hours=2)  # fenêtre active = 1 h
    asyncio.run(sessions.add(LiveSession(account_id=compte.id, form_id="f", cree_a=vieille,
                                         statut=SessionStatus.ACTIVE)))
    asyncio.run(uc.execute(compte, "f"))


def test_quota_depasse_renvoie_429():
    s = _seed()
    s.account.quota_sessions_jour = 0
    client = _client(s)
    r = client.post("/v1/integration/sessions", json={"form_id": "consult"}, headers={"X-API-Key": s.cle})
    assert r.status_code == 429 and "journalier" in r.text


# --- Chiffrement par compte ------------------------------------------------------
def test_secret_chiffre_par_compte():
    c = FernetSecretCipher(Fernet.generate_key().decode())
    jeton = c.encrypt("whsec_abc", account_id=1)
    assert jeton.startswith("a1:")
    assert c.decrypt(jeton, account_id=1) == "whsec_abc"
    with pytest.raises(ValueError):
        c.decrypt(jeton, account_id=2)  # recopié sur un autre compte : illisible
    with pytest.raises(ValueError):
        c.decrypt(jeton)


def test_anciens_secrets_restent_lisibles():
    c = FernetSecretCipher(Fernet.generate_key().decode())
    ancien = c.encrypt("whsec_old")  # format d'avant API-24.2 (clé maîtresse)
    assert c.decrypt(ancien, account_id=7) == "whsec_old"


# --- Journal d'audit ----------------------------------------------------------------
def test_journal_audit_consultable_par_la_plateforme():
    s = _seed()
    client = _client(s)
    auth = {"X-API-Key": s.cle}
    for _ in range(3):
        client.post("/v1/integration/sessions", json={"form_id": "consult", "mode": "dictee"}, headers=auth)
    assert client.get("/v1/audit").status_code == 401
    page = client.get("/v1/audit?limit=2", headers=auth).json()
    assert [e["action"] for e in page["events"]] == ["session.created"] * 2
    assert page["events"][0]["acteur"] == "api"
    assert page["events"][0]["details"]["mode"] == "dictee"
    suite = client.get(f"/v1/audit?limit=2&before={page['next_before']}", headers=auth).json()
    assert len(suite["events"]) == 1 and suite["next_before"] is None


def test_journal_isole_par_plateforme():
    s = _seed()
    asyncio.run(s.audit.add(AuditEvent(account_id=999, action="api_key.created", acteur="admin")))
    client = _client(s)
    events = client.get("/v1/audit", headers={"X-API-Key": s.cle}).json()["events"]
    assert events == []
