"""Fakes in-memory des ports de repository (DATA-1.2).

Réutilisés par les tests de cas d'usage (EPIC 3+) : ils honorent le même contrat que
les implémentations SQLAlchemy, sans base de données.
"""

from __future__ import annotations

from dataclasses import replace

from app.domain.entities import (
    CommitteeDecision,
    CommitteeMember,
    PractitionerTerm,
    Account,
    AuditEvent,
    ApiKey,
    FormDefinition,
    LiveSession,
    UsageRecord,
    WebhookDelivery,
    WebhookEndpoint,
)


class InMemoryAccountRepo:
    def __init__(self) -> None:
        self._items: dict[int, Account] = {}
        self._seq = 0

    async def add(self, account: Account) -> Account:
        self._seq += 1
        stored = replace(account, id=self._seq)
        self._items[self._seq] = stored
        return stored

    async def get(self, account_id: int) -> Account | None:
        return self._items.get(account_id)

    async def get_by_email(self, email: str) -> Account | None:
        return next((a for a in self._items.values() if a.email_contact == email), None)

    async def list(self) -> list[Account]:
        return list(self._items.values())

    async def update(self, account: Account) -> Account:
        self._items[account.id] = account
        return account


class InMemoryApiKeyRepo:
    def __init__(self) -> None:
        self._items: dict[int, ApiKey] = {}
        self._seq = 0

    async def add(self, key: ApiKey) -> ApiKey:
        self._seq += 1
        stored = replace(key, id=self._seq)
        self._items[self._seq] = stored
        return stored

    async def get_by_hash(self, key_hash: str) -> ApiKey | None:
        return next((k for k in self._items.values() if k.key_hash == key_hash), None)

    async def list_for_account(self, account_id: int) -> list[ApiKey]:
        return [k for k in self._items.values() if k.account_id == account_id]

    async def revoke(self, key_id: int) -> ApiKey | None:
        k = self._items.get(key_id)
        if k is None:
            return None
        revoked = replace(k, actif=False)
        self._items[key_id] = revoked
        return revoked


class InMemoryFormRepo:
    def __init__(self) -> None:
        self._items: dict[int, FormDefinition] = {}
        self._seq = 0

    async def add(self, form: FormDefinition) -> FormDefinition:
        self._seq += 1
        stored = replace(form, id=self._seq)
        self._items[self._seq] = stored
        return stored

    async def get(self, account_id: int, form_id: str) -> FormDefinition | None:
        candidats = [
            f for f in self._items.values() if f.account_id == account_id and f.form_id == form_id
        ]
        return max(candidats, key=lambda f: f.version) if candidats else None

    async def list_for_account(self, account_id: int) -> list[FormDefinition]:
        return [f for f in self._items.values() if f.account_id == account_id]

    async def update(self, form: FormDefinition) -> FormDefinition:
        self._items[form.id] = form
        return form


class InMemorySessionRepo:
    def __init__(self) -> None:
        self._items: dict[str, LiveSession] = {}

    async def add(self, session: LiveSession) -> LiveSession:
        self._items[session.id] = session
        return session

    async def get(self, session_id: str) -> LiveSession | None:
        return self._items.get(session_id)

    async def update(self, session: LiveSession) -> LiveSession:
        self._items[session.id] = session
        return session

    async def count_created_since(self, account_id: int, since, sandbox=None) -> int:
        return sum(1 for s in self._items.values() if s.account_id == account_id and s.cree_a >= since
                   and (sandbox is None or s.sandbox == sandbox))

    async def list_since(self, account_id: int, since) -> list[LiveSession]:
        lignes = [s for s in self._items.values() if s.account_id == account_id and s.cree_a >= since]
        return sorted(lignes, key=lambda s: s.cree_a)

    async def list_recent(self, account_id: int, limit: int = 50) -> list[LiveSession]:
        lignes = [s for s in self._items.values() if s.account_id == account_id]
        return sorted(lignes, key=lambda s: s.cree_a, reverse=True)[:limit]

    async def count_open(self, account_id: int, now, active_window_s: int, sandbox=None) -> int:
        from datetime import timedelta

        from app.domain.value_objects import SessionStatus

        def ouverte(s: LiveSession) -> bool:
            if s.statut is SessionStatus.PENDING:
                return s.expires_at is None or s.expires_at > now
            return s.statut is SessionStatus.ACTIVE and s.cree_a > now - timedelta(seconds=active_window_s)

        return sum(1 for s in self._items.values() if s.account_id == account_id and ouverte(s)
                   and (sandbox is None or s.sandbox == sandbox))

    async def practitioner_stats(self, account_id: int) -> list[dict]:
        stats: dict[str, dict] = {}
        for s in self._items.values():
            if s.account_id != account_id or not s.practitioner_id:
                continue
            d = stats.setdefault(s.practitioner_id, {"practitioner_id": s.practitioner_id,
                                                      "sessions": 0, "epellations": 0, "corrections": 0})
            d["sessions"] += 1
            d["epellations"] += s.nb_epellations
            d["corrections"] += s.nb_corrections
        return [stats[k] for k in sorted(stats)]


class InMemoryAuditRepo:
    def __init__(self) -> None:
        self._items: list[AuditEvent] = []

    async def add(self, event: AuditEvent) -> AuditEvent:
        stored = replace(event, id=len(self._items) + 1)
        self._items.append(stored)
        return stored

    async def list_for_account(self, account_id: int, limit: int = 50, before_id: int | None = None):
        lignes = [e for e in self._items if e.account_id == account_id
                  and (before_id is None or e.id < before_id)]
        return sorted(lignes, key=lambda e: e.id, reverse=True)[:limit]


class InMemoryUsageRepo:
    def __init__(self) -> None:
        self._items: list[UsageRecord] = []

    async def record(self, usage: UsageRecord) -> UsageRecord:
        stored = replace(usage, id=len(self._items) + 1)
        self._items.append(stored)
        return stored

    async def count_by_endpoint(self, account_id: int) -> dict[str, int]:
        compteur: dict[str, int] = {}
        for u in self._items:
            if u.account_id == account_id:
                compteur[u.endpoint] = compteur.get(u.endpoint, 0) + 1
        return compteur


class InMemoryWebhookEndpointRepo:
    def __init__(self) -> None:
        self._by_account: dict[int, WebhookEndpoint] = {}
        self._next = 1

    async def get_for_account(self, account_id: int) -> WebhookEndpoint | None:
        e = self._by_account.get(account_id)
        return replace(e) if e else None

    async def save(self, endpoint: WebhookEndpoint) -> WebhookEndpoint:
        existant = self._by_account.get(endpoint.account_id)
        stocke = replace(endpoint, id=existant.id if existant else self._next)
        if existant is None:
            self._next += 1
        self._by_account[endpoint.account_id] = stocke
        return replace(stocke)

    async def delete_for_account(self, account_id: int) -> None:
        self._by_account.pop(account_id, None)


class InMemoryWebhookDeliveryRepo:
    def __init__(self) -> None:
        self._by_event: dict[str, WebhookDelivery] = {}
        self._next = 1

    async def add(self, delivery: WebhookDelivery) -> WebhookDelivery:
        stocke = replace(delivery, id=self._next)
        self._next += 1
        self._by_event[delivery.event_id] = stocke
        return replace(stocke)

    async def get_by_event_id(self, event_id: str) -> WebhookDelivery | None:
        d = self._by_event.get(event_id)
        return replace(d) if d else None

    async def update(self, delivery: WebhookDelivery) -> WebhookDelivery:
        if delivery.event_id not in self._by_event:
            raise ValueError(delivery.event_id)
        self._by_event[delivery.event_id] = replace(delivery)
        return replace(delivery)

    async def list_for_account(self, account_id: int, limit: int = 50) -> list[WebhookDelivery]:
        lignes = [d for d in self._by_event.values() if d.account_id == account_id]
        return [replace(d) for d in sorted(lignes, key=lambda d: d.id or 0, reverse=True)[:limit]]

class InMemoryPractitionerTermRepo:
    def __init__(self) -> None:
        self._items: dict[int, PractitionerTerm] = {}
        self._next = 1

    async def find(self, account_id, practitioner_id, term_norm):
        from app.application.lexicon.practitioner import normalize_term

        return next((t for t in self._items.values() if t.account_id == account_id
                     and t.practitioner_id == practitioner_id
                     and normalize_term(t.term) == term_norm), None)

    async def get(self, account_id, term_id):
        t = self._items.get(term_id)
        return t if t is not None and t.account_id == account_id else None

    async def add(self, term):
        term.id = self._next
        self._next += 1
        self._items[term.id] = term
        return term

    async def update(self, term):
        self._items[term.id] = term
        return term

    async def list(self, account_id, practitioner_id=None, statut=None, limit=200):
        res = [t for t in self._items.values() if t.account_id == account_id
               and (practitioner_id is None or t.practitioner_id == practitioner_id)
               and (statut is None or t.statut.value == statut)]
        return sorted(res, key=lambda t: t.maj_a, reverse=True)[:limit]


class InMemoryCommitteeRepo:
    """Comité médical en mémoire (OPS-25.4)."""

    def __init__(self) -> None:
        self.membres: dict[int, CommitteeMember] = {}
        self.avis: list[CommitteeDecision] = []

    async def add_member(self, member):
        member.id = len(self.membres) + 1
        self.membres[member.id] = member
        return member

    async def get_member(self, member_id):
        return self.membres.get(member_id)

    async def list_members(self):
        return list(self.membres.values())

    async def update_member(self, member):
        self.membres[member.id] = member
        return member

    async def add_decision(self, decision):
        decision.id = len(self.avis) + 1
        self.avis.append(decision)
        return decision

    async def list_decisions(self, referentiel, version=None):
        return [d for d in self.avis if d.referentiel == referentiel and (version is None or d.version == version)]
