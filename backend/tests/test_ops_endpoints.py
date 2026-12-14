"""OBS-10.2 — endpoint /metrics et usage admin."""

from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from app.domain.entities import UsageRecord
from app.interface import deps
from app.interface.main import create_app
from tests.fakes import InMemorySessionRepo, InMemoryUsageRepo


def test_metrics_reservees_a_l_admin(client):
    """SEC-25.3 : volumes et latences ne sont pas publics."""
    assert client.get("/metrics").status_code == 401
    client.app.dependency_overrides[deps.require_admin] = lambda: "admin@local"
    r = client.get("/metrics")
    assert r.status_code == 200
    body = r.json()
    assert "counters" in body and "latencies" in body


def test_usage_admin():
    usage = InMemoryUsageRepo()
    asyncio.run(usage.record(UsageRecord(account_id=1, endpoint="session_create")))
    asyncio.run(usage.record(UsageRecord(account_id=1, endpoint="session_create")))

    app = create_app()
    app.dependency_overrides[deps.usage_repo] = lambda: usage
    app.dependency_overrides[deps.session_repo] = lambda: InMemorySessionRepo()
    app.dependency_overrides[deps.require_admin] = lambda: "admin@local"
    client = TestClient(app)

    r = client.get("/admin/api/accounts/1/usage")
    assert r.status_code == 200
    corps = r.json()
    assert corps["account_id"] == 1 and corps["counts"] == {"session_create": 2}
    assert len(corps["rapport"]["jours"]) == 30  # API-24.6 : rapport par jour
