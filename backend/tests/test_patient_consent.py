"""OPS-25.1 — Consentement du patient en mode ambiant : exigé, tracé, texte publié."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.application.consent import CONSENT_TEXT_FR, CONSENT_VERSION
from tests.test_integration_api import _client, _seed

URL = "/v1/integration/sessions"


def test_mode_ambiant_refuse_sans_consentement_et_trace_le_refus():
    s = _seed()
    client = _client(s)
    r = client.post(URL, json={"form_id": "consult", "mode": "ambiant"}, headers={"X-API-Key": s.cle})
    assert r.status_code == 422
    assert "consentement" in r.text and "/v1/consent" in r.text
    refus = asyncio.run(s.audit.list_for_account(s.account.id))[0]
    assert refus.action == "session.refused" and refus.details["raison"] == "consentement_absent"
    assert asyncio.run(s.sessions.list_recent(s.account.id)) == []


def test_consentement_enregistre_et_journalise_sans_identite():
    s = _seed()
    client = _client(s)
    recueil = (datetime.now(tz=timezone.utc) - timedelta(minutes=5)).isoformat()
    r = client.post(URL, json={
        "form_id": "consult", "mode": "ambiant",
        "patient_consent": {"method": "ecrit", "obtained_at": recueil},
    }, headers={"X-API-Key": s.cle})
    assert r.status_code == 201 and r.json()["consent_version"] == CONSENT_VERSION
    session = asyncio.run(s.sessions.get(r.json()["session_id"]))
    assert session.consentement_methode.value == "ecrit"
    assert session.consentement_a.isoformat() == recueil
    assert session.consentement_version == CONSENT_VERSION
    trace = asyncio.run(s.audit.list_for_account(s.account.id))[0]
    assert trace.action == "consent.recorded" and trace.cible == session.id
    assert set(trace.details) == {"methode", "version", "mode", "recueilli_a"}


def test_methode_inconnue_ou_date_future_refusees():
    s = _seed()
    client = _client(s)
    auth = {"X-API-Key": s.cle}
    inconnue = {"form_id": "consult", "mode": "ambiant", "patient_consent": {"method": "tacite"}}
    assert client.post(URL, json=inconnue, headers=auth).status_code == 422
    demain = (datetime.now(tz=timezone.utc) + timedelta(days=1)).isoformat()
    future = {"form_id": "consult", "mode": "ambiant",
              "patient_consent": {"method": "oral", "obtained_at": demain}}
    assert client.post(URL, json=future, headers=auth).status_code == 422


def test_modes_guide_et_dictee_sans_consentement():
    """Seul le médecin parle : pas de consentement exigé (accepté s'il est fourni)."""
    s = _seed()
    client = _client(s)
    auth = {"X-API-Key": s.cle}
    for mode in ("guide", "dictee"):
        r = client.post(URL, json={"form_id": "consult", "mode": mode}, headers=auth)
        assert r.status_code == 201 and r.json()["consent_version"] is None


def test_copie_frontend_du_texte_identique():
    """Le widget embarque le texte (pas de clé API) : il doit rester celui de l'API."""
    source = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "consent.ts").read_text(encoding="utf-8")
    version = re.search(r'CONSENT_VERSION = "([^"]+)"', source).group(1)
    bloc = source.split("export const CONSENT_TEXT_FR =", 1)[1].split(";", 1)[0]
    texte = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', bloc))
    assert version == CONSENT_VERSION
    assert texte == CONSENT_TEXT_FR


def test_texte_de_consentement_publie():
    s = _seed()
    client = _client(s)
    info = client.get("/v1/consent", headers={"X-API-Key": s.cle}).json()
    assert info["version"] == CONSENT_VERSION and info["modes_concernes"] == ["ambiant"]
    assert "2013-450" in info["texte"] and "refuser" in info["texte"]
    assert {m["id"] for m in info["methodes"]} == {"oral", "ecrit", "plateforme"}
    assert client.get("/v1/consent").status_code == 401
