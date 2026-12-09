"""Worker de livraison des webhooks (INT-16.3).

Toutes les `interval_s` secondes, traite les événements échus de la file (premiers envois et
réessais). Chaque passage ouvre sa propre session de base (hors requête HTTP). Démarré au
`lifespan` de l'application quand les webhooks sont activés (`WEBHOOK_ENC_KEY`).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Awaitable, Callable

logger = logging.getLogger(__name__)

Tick = Callable[[datetime], Awaitable[int]]


def utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


class WebhookWorker:
    def __init__(self, tick: Tick, *, interval_s: float = 5.0, clock: Callable[[], datetime] = utcnow) -> None:
        self._tick = tick
        self._interval_s = interval_s
        self._clock = clock
        self._task: asyncio.Task | None = None

    async def run_once(self) -> int:
        """Un passage : traite les échus jusqu'à vider la fenêtre courante."""
        total = 0
        while True:
            n = await self._tick(self._clock())
            total += n
            if n == 0:
                return total

    async def _loop(self) -> None:
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — le worker ne meurt jamais sur une erreur
                logger.exception("Worker webhooks : passage en échec")
            await asyncio.sleep(self._interval_s)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="webhook-worker")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None


def build_sql_tick(queue, sender, cipher) -> Tick:
    """Passage de livraison avec des repos SQL sur une session ouverte pour l'occasion."""
    from app.application.webhooks.delivery import DeliverDueWebhooks
    from app.infrastructure.db.engine import get_sessionmaker
    from app.infrastructure.db.repositories import SqlWebhookDeliveryRepo, SqlWebhookEndpointRepo

    async def tick(now: datetime) -> int:
        async with get_sessionmaker()() as session:
            uc = DeliverDueWebhooks(
                queue, sender, SqlWebhookEndpointRepo(session), SqlWebhookDeliveryRepo(session), cipher
            )
            return await uc.execute(now)

    return tick
