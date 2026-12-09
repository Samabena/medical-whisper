"""Signature des webhooks (INT-16.2), même principe que Stripe ou GitHub.

En-têtes envoyés :
    X-VTF-Timestamp : secondes Unix de l'envoi
    X-VTF-Signature : v1=<hex HMAC-SHA256(secret, f"{timestamp}.{corps brut}")>
                      (pendant une rotation : « v1=<nouveau>,v1=<ancien> »)
    X-VTF-Event-Id  : identifiant unique de l'événement (dédoublonnage côté plateforme)

La plateforme recalcule la signature sur le corps BRUT, la compare en temps constant et
refuse tout message de plus de 5 minutes (rejeu). `verify_signature` est la référence
reprise par le SDK.
"""

from __future__ import annotations

import hashlib
import hmac
import time

SCHEME = "v1"
TOLERANCE_S = 300
HEADER_TIMESTAMP = "X-VTF-Timestamp"
HEADER_SIGNATURE = "X-VTF-Signature"
HEADER_EVENT_ID = "X-VTF-Event-Id"


def compute_signature(secret: str, timestamp: int, body: bytes) -> str:
    message = str(timestamp).encode("ascii") + b"." + body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def signature_header(secrets: list[str], timestamp: int, body: bytes) -> str:
    """Valeur de `X-VTF-Signature` : une signature par secret valide (rotation)."""
    if not secrets:
        raise ValueError("Aucun secret pour signer le webhook.")
    return ",".join(f"{SCHEME}={compute_signature(s, timestamp, body)}" for s in secrets)


def signed_headers(secrets: list[str], body: bytes, event_id: str, now: float | None = None) -> dict[str, str]:
    ts = int(now if now is not None else time.time())
    return {
        HEADER_TIMESTAMP: str(ts),
        HEADER_SIGNATURE: signature_header(secrets, ts, body),
        HEADER_EVENT_ID: event_id,
        "Content-Type": "application/json",
    }


def verify_signature(
    secret: str,
    body: bytes,
    timestamp: str,
    signature: str,
    *,
    tolerance_s: int = TOLERANCE_S,
    now: float | None = None,
) -> bool:
    """Vrai si l'une des signatures `v1=` correspond et que l'horodatage est récent."""
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs((now if now is not None else time.time()) - ts) > tolerance_s:
        return False
    attendue = compute_signature(secret, ts, body)
    for partie in (signature or "").split(","):
        schema, _, valeur = partie.strip().partition("=")
        if schema == SCHEME and hmac.compare_digest(valeur, attendue):
            return True
    return False
