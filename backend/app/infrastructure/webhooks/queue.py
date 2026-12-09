"""Files de livraison des webhooks (INT-16.3) : implémentent WebhookQueuePort.

- `InMemoryWebhookQueue` : dev et tests, mono-instance, perdue au redémarrage.
- `RedisWebhookQueue` : prod. Un ZSET des échéances (score = horodatage), un HASH par
  événement, un pointeur par `coalesce_key`. `ZREM` sert de prise de possession : avec
  plusieurs workers, un événement n'est livré qu'une fois.

En mode léger, les corps ne contiennent aucune donnée clinique ; en mode complet, les
valeurs du formulaire restent dans Redis jusqu'à la livraison (choix assumé du compte).
"""

from __future__ import annotations

import base64
import json
from dataclasses import replace
from datetime import datetime, timezone

from app.application.ports.webhooks import QueuedEvent


def _encode(e: QueuedEvent) -> str:
    return json.dumps(
        {
            "event_id": e.event_id,
            "account_id": e.account_id,
            "event_type": e.event_type,
            "body": base64.b64encode(e.body).decode("ascii"),
            "due_at": e.due_at.timestamp(),
            "attempt": e.attempt,
            "coalesce_key": e.coalesce_key,
        }
    )


def _decode(raw: str | bytes) -> QueuedEvent:
    d = json.loads(raw)
    return QueuedEvent(
        event_id=d["event_id"],
        account_id=int(d["account_id"]),
        event_type=d["event_type"],
        body=base64.b64decode(d["body"]),
        due_at=datetime.fromtimestamp(float(d["due_at"]), tz=timezone.utc),
        attempt=int(d["attempt"]),
        coalesce_key=d.get("coalesce_key"),
    )


class InMemoryWebhookQueue:
    def __init__(self) -> None:
        self._events: dict[str, QueuedEvent] = {}
        self._coalesce: dict[str, str] = {}

    async def push(self, event: QueuedEvent) -> list[str]:
        remplaces: list[str] = []
        if event.coalesce_key:
            ancien = self._coalesce.get(event.coalesce_key)
            if ancien and ancien != event.event_id and self._events.pop(ancien, None):
                remplaces.append(ancien)
            self._coalesce[event.coalesce_key] = event.event_id
        self._events[event.event_id] = replace(event)
        return remplaces

    async def pop_due(self, now: datetime, limit: int = 20) -> list[QueuedEvent]:
        echus = sorted(
            (e for e in self._events.values() if e.due_at <= now), key=lambda e: e.due_at
        )[:limit]
        for e in echus:
            del self._events[e.event_id]
            if e.coalesce_key and self._coalesce.get(e.coalesce_key) == e.event_id:
                del self._coalesce[e.coalesce_key]
        return echus

    def __len__(self) -> int:
        return len(self._events)


class RedisWebhookQueue:
    def __init__(self, redis, prefix: str = "vtf:wh") -> None:  # redis.asyncio.Redis
        self._r = redis
        self._due = f"{prefix}:due"
        self._ev = f"{prefix}:ev:"
        self._co = f"{prefix}:co:"

    async def push(self, event: QueuedEvent) -> list[str]:
        remplaces: list[str] = []
        if event.coalesce_key:
            ancien = await self._r.set(self._co + event.coalesce_key, event.event_id, get=True)
            if isinstance(ancien, bytes):
                ancien = ancien.decode()
            if ancien and ancien != event.event_id and await self._r.zrem(self._due, ancien):
                await self._r.delete(self._ev + ancien)
                remplaces.append(ancien)
        pipe = self._r.pipeline()
        pipe.set(self._ev + event.event_id, _encode(event))
        pipe.zadd(self._due, {event.event_id: event.due_at.timestamp()})
        await pipe.execute()
        return remplaces

    async def pop_due(self, now: datetime, limit: int = 20) -> list[QueuedEvent]:
        ids = await self._r.zrangebyscore(self._due, 0, now.timestamp(), start=0, num=limit)
        events: list[QueuedEvent] = []
        for raw_id in ids:
            event_id = raw_id.decode() if isinstance(raw_id, bytes) else raw_id
            if not await self._r.zrem(self._due, event_id):
                continue  # pris par un autre worker
            raw = await self._r.getdel(self._ev + event_id)
            if raw is None:
                continue
            event = _decode(raw)
            if event.coalesce_key:
                cle = self._co + event.coalesce_key
                pointe = await self._r.get(cle)
                if (pointe.decode() if isinstance(pointe, bytes) else pointe) == event_id:
                    await self._r.delete(cle)
            events.append(event)
        return events
