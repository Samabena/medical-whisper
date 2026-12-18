"""Envoi HTTP signé des webhooks (INT-16.2) : implémente WebhookSenderPort.

Une réponse 2xx vaut accusé de réception. Les redirections ne sont pas suivies (l'URL
déclarée est celle qui reçoit). Le corps de la réponse n'est jamais journalisé.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from urllib.parse import urlsplit

import httpx

from app.application.ports.webhooks import SendResult
from app.infrastructure.webhooks.signature import signed_headers

logger = logging.getLogger(__name__)
USER_AGENT = "VoiceToForm-Webhook/1"


def adresse_interdite(ip: str, *, reseaux_prives: bool = False) -> bool:
    """SEC-25.3 : boucle locale, lien local (métadonnées cloud 169.254.169.254), multicast,
    adresse nulle — toujours interdits.

    Toute autre adresse non publique (10/8, 172.16/12, 192.168/16, 100.64/10 de Tailscale,
    fc00::/7…) l'est aussi, sauf `reseaux_prives` (on-premise : webhook vers le SI de
    l'hôpital). Sans cela, en SaaS, une plateforme pourrait viser le réseau Docker interne
    (Redis, Postgres, Piper) et en déduire les ports ouverts d'après le message d'erreur."""
    try:
        a = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return True
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    if a.is_loopback or a.is_link_local or a.is_multicast or a.is_unspecified or a.is_reserved:
        return True
    return not reseaux_prives and not a.is_global


async def resoudre(hote: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(hote, 443, type=socket.SOCK_STREAM)
    return [i[4][0] for i in infos]


async def cible_refusee(
    url: str, resolver=resoudre, *, reseaux_prives: bool = False
) -> str | None:
    """Raison du refus, ou None. Toutes les adresses de l'hôte sont vérifiées."""
    hote = urlsplit(url).hostname or ""
    try:
        adresses = [hote] if _est_ip(hote) else await resolver(hote)
    except OSError:
        return None  # DNS en échec : l'envoi échouera de lui-même (et sera réessayé)
    if any(adresse_interdite(a, reseaux_prives=reseaux_prives) for a in adresses):
        return "adresse de destination interdite (non publique ou métadonnées)"
    return None


def _est_ip(hote: str) -> bool:
    try:
        ipaddress.ip_address(hote)
        return True
    except ValueError:
        return False


class HttpxWebhookSender:
    def __init__(
        self, *, timeout_s: float = 10.0, transport: httpx.AsyncBaseTransport | None = None,
        resolver=None, allow_private_networks: bool = False,
    ) -> None:
        # Vérification des adresses sur le vrai réseau ; un transport de test n'en a pas besoin.
        self._resolver = resolver or (resoudre if transport is None else None)
        self._reseaux_prives = allow_private_networks
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_s),
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
            transport=transport,
        )

    async def send(self, url: str, body: bytes, secrets: list[str], event_id: str) -> SendResult:
        if self._resolver is not None:
            refus = await cible_refusee(url, self._resolver, reseaux_prives=self._reseaux_prives)
            if refus:
                logger.warning("Webhook refusé vers %s : %s", urlsplit(url).hostname, refus)
                return SendResult(False, None, refus)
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
