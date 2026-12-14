"""API-24.6 — Suivi de consommation : rapport par jour, endpoint du portail."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from app.application.usage_report import usage_report
from app.domain.entities import LiveSession
from app.domain.value_objects import SessionStatus
from tests.test_integration_api import _client, _seed

NOW = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)


def _s(jours_avant: int, *, audio: float = 0.0, minutes: float | None = None, sandbox=False,
       statut=SessionStatus.COMPLETED) -> LiveSession:
    cree = NOW - timedelta(days=jours_avant, hours=1)
    s = LiveSession(account_id=1, form_id="f", cree_a=cree, statut=statut, sandbox=sandbox,
                    audio_secondes=audio)
    if minutes is not None:
        s.ouverte_a, s.terminee_a = cree, cree + timedelta(minutes=minutes)
    return s


def test_rapport_par_jour_avec_jours_vides():
    sessions = [
        _s(0, audio=90, minutes=4),
        _s(0, audio=30, minutes=1, statut=SessionStatus.CLOSED),
        _s(0, sandbox=True, audio=60, minutes=2),
        _s(2, audio=120, minutes=5),
        _s(10, audio=999),  # hors période (7 jours) : ignorée
    ]
    r = usage_report(sessions, 7, now=NOW)
    assert r["depuis"] == "2026-12-08" and len(r["jours"]) == 7
    assert [j["jour"] for j in r["jours"]][-1] == "2026-12-14"
    aujourd_hui = r["jours"][-1]
    assert aujourd_hui == {"jour": "2026-12-14", "sessions": 2, "sessions_sandbox": 1, "validees": 2,
                           "minutes_audio": 3.0, "minutes_connexion": 7.0}
    assert r["jours"][-2]["sessions"] == 0  # jour vide présent
    assert r["total"] == {"sessions": 3, "sessions_sandbox": 1, "validees": 3,
                          "minutes_audio": 5.0, "minutes_connexion": 12.0}


def test_session_jamais_ouverte_compte_sans_minutes():
    r = usage_report([_s(0, statut=SessionStatus.PENDING)], 1, now=NOW)
    assert r["total"]["sessions"] == 1 and r["total"]["minutes_connexion"] == 0


def test_endpoint_consommation_du_portail():
    s = _seed()
    client = _client(s)
    auth = {"X-API-Key": s.cle}
    sid = client.post("/v1/integration/sessions", json={"form_id": "consult"}, headers=auth).json()["session_id"]
    session = asyncio.run(s.sessions.get(sid))
    session.audio_secondes = 150.0
    r = client.get("/v1/usage?days=7", headers=auth)
    assert r.status_code == 200
    assert r.json()["total"]["sessions"] == 1 and r.json()["total"]["minutes_audio"] == 2.5
    assert client.get("/v1/usage").status_code == 401
    assert client.get("/v1/usage?days=365", headers=auth).status_code == 422
