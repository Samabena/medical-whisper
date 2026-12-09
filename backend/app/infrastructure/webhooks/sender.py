"""Envoi HTTP signé des webhooks (INT-16.2) : implémente WebhookSenderPort.

Une réponse 2xx vaut accusé de réception. Les redirections ne sont pas suivies (l'URL
déclarée est celle qui reçoit). Le corps de la réponse n'est jamais journalisé.
"""

from __future__ import annotations

import logging

import httpx

from app.application.ports.webhooks import SendResult
from app.infrastructure.webhooks.signature import signed_headers

logger = logging.getLogger(__name__)
USER_AGENT = "VoiceToForm-Webhook/1"


class HttpxWebhookSender:
    def __init__(self, *, timeout_s: float = 10.0, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_s),
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
            transport=transport,
        )

    async def send(self, url: str, body: bytes, secrets: list[str], event_id: str) -> SendResult:
        headers = signed_headers(secrets, body, event_id)
        try:
            resp = await self._http.post(url, content=body, headers=headers)
        except httpx.TimeoutException:
            return SendResult(False, None, "délai dépassé")
        except httpx.TransportError as exc:
            return SendResult(False, None, f"connexion impossible ({type(exc).__name__})")
        if 200 <= resp.status_code < 300:
            return SendResult(True, resp.status_code)
        return SendResult(False, resp.status_code, f"HTTP {resp.status_code}")

    async def aclose(self) -> None:
        await self._http.aclose()
