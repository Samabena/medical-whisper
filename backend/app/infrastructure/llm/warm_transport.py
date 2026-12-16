"""Connexions vers llama-server gardées ouvertes pendant les sessions (LIVE-20.3).

Rouvrir une connexion à travers le tunnel coûte environ une seconde, et llama-server ferme toute
connexion inactive depuis 5 s : sans entretien, presque chaque tour de parole payait ce prix.

Quelques voies d'une connexion chacune : une requête prend la voie libre la plus récemment
utilisée ; pendant une session, une petite requête entretient les voies inactives, UNE à la fois,
pour que les autres restent libres. Voies toutes occupées : pool de secours ordinaire.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import AsyncIterator, Callable

import httpx

logger = logging.getLogger(__name__)

LANES = 3  # réponse + extraction en parallèle, et une voie en cours d'entretien
PING_AFTER_S = 1.5
# Sous les 5 s de llama-server, trajet compris : au-delà, le serveur fermerait la connexion au
# moment même où la requête part.
EXPIRY_S = 4.0


@dataclass
class _Lane:
    transport: httpx.AsyncBaseTransport
    busy: bool = False
    last: float = 0.0  # fin du dernier échange complet ; 0 = connexion à ouvrir


class _LaneStream(httpx.AsyncByteStream):
    """Corps de réponse qui libère sa voie à la fermeture."""

    def __init__(self, inner: httpx.AsyncByteStream, lane: _Lane) -> None:
        self._inner, self._lane, self._lu = inner, lane, False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for bloc in self._inner:
            yield bloc
        self._lu = True

    async def aclose(self) -> None:
        try:
            await self._inner.aclose()
        finally:
            # Flux abandonné (l'utilisateur coupe l'agent) : la connexion a été fermée.
            self._lane.last = time.monotonic() if self._lu else 0.0
            self._lane.busy = False


def _http_transport(max_connections: int = 1) -> httpx.AsyncBaseTransport:
    return httpx.AsyncHTTPTransport(limits=httpx.Limits(
        max_connections=max_connections, max_keepalive_connections=max_connections,
        keepalive_expiry=EXPIRY_S,
    ))


class WarmTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        lanes: int = LANES,
        factory: Callable[..., httpx.AsyncBaseTransport] = _http_transport,
        ping_after_s: float = PING_AFTER_S,
    ) -> None:
        self._lanes = [_Lane(factory()) for _ in range(lanes)]
        self._overflow = factory(100)
        self._ping_after_s = ping_after_s
        self._holders = 0
        self._task: asyncio.Task[None] | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        libres = [lane for lane in self._lanes if not lane.busy]
        if not libres:
            return await self._overflow.handle_async_request(request)
        return await self._send(max(libres, key=lambda lane: lane.last), request)

    async def _send(self, lane: _Lane, request: httpx.Request) -> httpx.Response:
        lane.busy = True
        try:
            resp = await lane.transport.handle_async_request(request)
        except BaseException:  # annulation comprise : la voie ne doit pas rester occupée
            lane.busy, lane.last = False, 0.0
            raise
        resp.stream = _LaneStream(resp.stream, lane)  # type: ignore[arg-type]
        return resp

    # --- Entretien -------------------------------------------------------------
    def hold(self, ping: Callable[[], httpx.Request]) -> Callable[[], None]:
        """Entretient les voies jusqu'à l'appel de la fonction rendue (une par session)."""
        self._holders += 1
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._entretenir(ping))
        rendu = False

        def relacher() -> None:
            nonlocal rendu
            if rendu:
                return
            rendu = True
            self._holders -= 1
            if self._holders == 0 and self._task is not None:
                self._task.cancel()
                self._task = None

        return relacher

    async def _entretenir(self, ping: Callable[[], httpx.Request]) -> None:
        while True:
            seuil = time.monotonic() - self._ping_after_s
            froides = [lane for lane in self._lanes if not lane.busy and lane.last <= seuil]
            if not froides:
                await asyncio.sleep(0.1)
                continue
            try:
                resp = await self._send(min(froides, key=lambda lane: lane.last), ping())
                try:
                    await resp.aread()
                finally:
                    await resp.aclose()
            except httpx.HTTPError as exc:  # la vraie requête signalera la panne
                logger.debug("Entretien de la connexion LLM en échec : %r", exc)
                await asyncio.sleep(1)

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None
        for transport in [*(lane.transport for lane in self._lanes), self._overflow]:
            await transport.aclose()
