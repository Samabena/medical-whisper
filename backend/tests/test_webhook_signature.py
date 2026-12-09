"""INT-16.2 — signature HMAC des webhooks et envoi httpx."""

from __future__ import annotations

import hashlib
import hmac

import httpx
import pytest

from app.infrastructure.webhooks.sender import HttpxWebhookSender
from app.infrastructure.webhooks.signature import (
    compute_signature,
    signature_header,
    signed_headers,
    verify_signature,
)

BODY = b'{"event_id":"evt_1","type":"session.completed"}'


def test_vecteur_connu():
    attendu = hmac.new(b"whsec_test", b"1700000000." + BODY, hashlib.sha256).hexdigest()
    assert compute_signature("whsec_test", 1700000000, BODY) == attendu
    assert signature_header(["whsec_test"], 1700000000, BODY) == f"v1={attendu}"


def test_deux_signatures_pendant_la_rotation_et_verification_par_chacun():
    h = signed_headers(["nouveau", "ancien"], BODY, "evt_1", now=1700000000)
    assert h["X-VTF-Signature"].count("v1=") == 2
    assert h["X-VTF-Event-Id"] == "evt_1" and h["X-VTF-Timestamp"] == "1700000000"
    for secret in ("nouveau", "ancien"):
        assert verify_signature(secret, BODY, h["X-VTF-Timestamp"], h["X-VTF-Signature"],
                                now=1700000010)
    assert not verify_signature("autre", BODY, h["X-VTF-Timestamp"], h["X-VTF-Signature"],
                                now=1700000010)


def test_rejet_si_corps_modifie_ou_trop_vieux_ou_mal_forme():
    h = signed_headers(["s"], BODY, "evt", now=1700000000)
    ts, sig = h["X-VTF-Timestamp"], h["X-VTF-Signature"]
    assert not verify_signature("s", BODY + b" ", ts, sig, now=1700000000)
    assert not verify_signature("s", BODY, ts, sig, now=1700000000 + 301)  # rejeu > 5 min
    assert verify_signature("s", BODY, ts, sig, now=1700000000 + 299)
    assert not verify_signature("s", BODY, "pas-un-nombre", sig, now=1700000000)
    assert not verify_signature("s", BODY, ts, "v0=" + sig[3:], now=1700000000)


def test_sans_secret_refuse():
    with pytest.raises(ValueError):
        signature_header([], 1, BODY)


async def test_envoi_signe_2xx():
    recu: dict = {}

    def handler(req: httpx.Request) -> httpx.Response:
        recu["headers"] = req.headers
        recu["body"] = req.content
        return httpx.Response(204)

    sender = HttpxWebhookSender(transport=httpx.MockTransport(handler))
    res = await sender.send("https://p.ci/hook", BODY, ["s"], "evt_1")
    assert res.ok and res.status == 204
    assert recu["body"] == BODY
    h = recu["headers"]
    assert verify_signature("s", recu["body"], h["x-vtf-timestamp"], h["x-vtf-signature"])
    assert h["user-agent"].startswith("VoiceToForm-Webhook")


@pytest.mark.parametrize("code", [301, 400, 500, 503])
async def test_non_2xx_est_un_echec_sans_suivre_les_redirections(code):
    def handler(req):
        return httpx.Response(code, headers={"location": "https://ailleurs/"}, text="détail interne")

    res = await HttpxWebhookSender(transport=httpx.MockTransport(handler)).send(
        "https://p.ci/hook", BODY, ["s"], "e"
    )
    assert not res.ok and res.status == code and res.error == f"HTTP {code}"
    assert "détail" not in res.error  # le corps de la réponse n'est jamais conservé


async def test_erreurs_reseau():
    def lent(req):
        raise httpx.ReadTimeout("lent", request=req)

    def refuse(req):
        raise httpx.ConnectError("refused", request=req)

    r1 = await HttpxWebhookSender(transport=httpx.MockTransport(lent)).send("https://p", BODY, ["s"], "e")
    r2 = await HttpxWebhookSender(transport=httpx.MockTransport(refuse)).send("https://p", BODY, ["s"], "e")
    assert (r1.ok, r1.error) == (False, "délai dépassé")
    assert not r2.ok and r2.error.startswith("connexion impossible")
