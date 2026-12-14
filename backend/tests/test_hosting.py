"""OPS-25.2 — Hébergement : données réelles seulement en région autorisée, démo signalée."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.infrastructure.config import Settings
from app.interface import deps
from tests.test_integration_api import _client, _seed

BASE = {"jwt_secret": "x" * 40, "admin_password": "test-admin-password"}


def test_defaut_sur_donnees_fictives():
    s = Settings(**BASE)
    assert s.real_patient_data is False


def test_donnees_reelles_refusees_hors_region_autorisee():
    with pytest.raises(ValidationError, match="US-CA"):
        Settings(**BASE, real_patient_data=True, processing_region="US-CA", speech_agent="omni")


def test_donnees_reelles_refusees_avec_l_agent_de_demo():
    with pytest.raises(ValidationError, match="stub"):
        Settings(**BASE, real_patient_data=True, processing_region="CI", speech_agent="stub")


def test_donnees_reelles_acceptees_en_cote_d_ivoire_ou_region_ajoutee():
    assert Settings(**BASE, real_patient_data=True, processing_region="ci", speech_agent="omni")
    s = Settings(**BASE, real_patient_data=True, processing_region="SN", speech_agent="omni",
                 real_data_regions=["CI", "SN"])
    assert s.processing_region == "SN"


def test_instance_de_demo_signalee_a_la_plateforme():
    s = _seed()
    client = _client(s)
    auth = {"X-API-Key": s.cle}
    info = client.get("/v1/hosting", headers=auth).json()
    assert info["donnees"] == "fictives" and "fictives" in info["avertissement"]
    session = client.post("/v1/integration/sessions", json={"form_id": "consult"}, headers=auth).json()
    assert session["donnees"] == "fictives"


def test_instance_en_donnees_reelles():
    s = _seed()
    client = _client(s)
    reelle = Settings(**BASE, real_patient_data=True, processing_region="CI", speech_agent="omni")
    client.app.dependency_overrides[deps.settings] = lambda: reelle
    auth = {"X-API-Key": s.cle}
    info = client.get("/v1/hosting", headers=auth).json()
    assert info == {"donnees": "reelles", "region": "CI", "avertissement": None}
    session = client.post("/v1/integration/sessions", json={"form_id": "consult"}, headers=auth).json()
    assert session["donnees"] == "reelles"
