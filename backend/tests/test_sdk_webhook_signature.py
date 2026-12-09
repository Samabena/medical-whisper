"""SDK-16.6 — le `verify_signature` du SDK Python accepte exactement ce que signe le backend."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app.infrastructure.webhooks.signature import signed_headers

_SDK = Path(__file__).resolve().parents[2] / "sdk" / "python" / "voice_to_form_client.py"


@pytest.fixture(scope="module")
def sdk():
    spec = importlib.util.spec_from_file_location("voice_to_form_client", _SDK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


BODY = json.dumps({"event_id": "evt_1", "type": "session.completed", "statut": "termine"}).encode()
NOW = 1_800_000_000


def test_signature_du_backend_acceptee(sdk):
    h = signed_headers(["whsec_a"], BODY, "evt_1", now=NOW)
    assert sdk.verify_signature("whsec_a", BODY, h["X-VTF-Timestamp"], h["X-VTF-Signature"], now=NOW + 10)
    assert sdk.parse_webhook.__doc__  # présent


def test_rotation_les_deux_secrets_valides(sdk):
    h = signed_headers(["whsec_neuf", "whsec_ancien"], BODY, "evt_1", now=NOW)
    for s in ("whsec_neuf", "whsec_ancien"):
        assert sdk.verify_signature(s, BODY, h["X-VTF-Timestamp"], h["X-VTF-Signature"], now=NOW)
    assert not sdk.verify_signature("autre", BODY, h["X-VTF-Timestamp"], h["X-VTF-Signature"], now=NOW)


def test_refus_corps_modifie_rejeu_et_entetes_absents(sdk):
    h = signed_headers(["whsec_a"], BODY, "evt_1", now=NOW)
    ts, sig = h["X-VTF-Timestamp"], h["X-VTF-Signature"]
    assert not sdk.verify_signature("whsec_a", BODY + b" ", ts, sig, now=NOW)
    assert not sdk.verify_signature("whsec_a", BODY, ts, sig, now=NOW + 301)
    assert not sdk.verify_signature("whsec_a", BODY, "", sig, now=NOW)
    assert not sdk.verify_signature("whsec_a", BODY, ts, "", now=NOW)


def test_parse_webhook(sdk, monkeypatch):
    monkeypatch.setattr(sdk.time, "time", lambda: NOW)
    h = signed_headers(["whsec_a"], BODY, "evt_1", now=NOW)
    entetes = {k.lower(): v for k, v in h.items()}  # casse indifférente
    assert sdk.parse_webhook("whsec_a", BODY, entetes)["type"] == "session.completed"
    with pytest.raises(sdk.WebhookSignatureError):
        sdk.parse_webhook("mauvais", BODY, h)


def test_tentatives_couvertes_par_la_retention():
    from app.application.webhooks.delivery import attempts_within

    assert attempts_within(0) == 1
    assert attempts_within(600) == 3  # défaut : envoi + réessais à 1 min et 5 min
    assert attempts_within(2160) == 4
    assert attempts_within(10**6) == 6  # toute la fenêtre de réessais
