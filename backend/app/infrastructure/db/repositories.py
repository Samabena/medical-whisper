"""Implémentations SQLAlchemy des ports de repository (DATA-1.3 / DATA-1.4).

Chaque repo reçoit une `AsyncSession` (unité de travail par requête). Les méthodes
renvoient des **entités du domaine**, jamais des objets ORM.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select, true

from app.domain.entities import (
    Account,
    AuditEvent,
    ApiKey,
    FormDefinition,
    LiveSession,
    PractitionerTerm,
    UsageRecord,
    WebhookDelivery,
    WebhookEndpoint,
)
from app.domain.value_objects import SessionStatus
from app.infrastructure.db import mappers as m
from app.infrastructure.db.models import (
    AccountORM,
    AuditEventORM,
    ApiKeyORM,
    FormDefinitionORM,
    LiveSessionORM,
    PractitionerTermORM,
    UsageRecordORM,
    WebhookDeliveryORM,
    WebhookEndpointORM,
)
from sqlalchemy.ext.asyncio import AsyncSession


class SqlAccountRepo:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, account: Account) -> Account:
        orm = m.apply_account(AccountORM(), account)
        self._s.add(orm)
        await self._s.commit()
        await self._s.refresh(orm)
        return m.account_to_domain(orm)

    async def get(self, account_id: int) -> Account | None:
        orm = await self._s.get(AccountORM, account_id)
        return m.account_to_domain(orm) if orm else None

    async def get_by_email(self, email: str) -> Account | None:
        res = await self._s.execute(
            select(AccountORM).where(AccountORM.email_contact == email)
        )
        orm = res.scalar_one_or_none()
        return m.account_to_domain(orm) if orm else None

    async def list(self) -> list[Account]:
        res = await self._s.execute(select(AccountORM).order_by(AccountORM.id))
        return [m.account_to_domain(o) for o in res.scalars().all()]

    async def update(self, account: Account) -> Account:
        orm = await self._s.get(AccountORM, account.id)
        if orm is None:
            raise ValueError(f"Compte {account.id} introuvable.")
        m.apply_account(orm, account)
        await self._s.commit()
        await self._s.refresh(orm)
        return m.account_to_domain(orm)


class SqlApiKeyRepo:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, key: ApiKey) -> ApiKey:
        orm = ApiKeyORM(
            account_id=key.account_id,
            label=key.label,
            key_prefix=key.key_prefix,
            key_hash=key.key_hash,
            actif=key.actif,
            cree_a=key.cree_a,
            sandbox=key.sandbox,
        )
        self._s.add(orm)
        await self._s.commit()
        await self._s.refresh(orm)
        return m.apikey_to_domain(orm)

    async def get_by_hash(self, key_hash: str) -> ApiKey | None:
        res = await self._s.execute(select(ApiKeyORM).where(ApiKeyORM.key_hash == key_hash))
        orm = res.scalar_one_or_none()
        return m.apikey_to_domain(orm) if orm else None

    async def list_for_account(self, account_id: int) -> list[ApiKey]:
        res = await self._s.execute(
            select(ApiKeyORM).where(ApiKeyORM.account_id == account_id).order_by(ApiKeyORM.id)
        )
        return [m.apikey_to_domain(o) for o in res.scalars().all()]

    async def revoke(self, key_id: int) -> ApiKey | None:
        orm = await self._s.get(ApiKeyORM, key_id)
        if orm is None:
            return None
        orm.actif = False
        await self._s.commit()
        await self._s.refresh(orm)
        return m.apikey_to_domain(orm)


class SqlFormRepo:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, form: FormDefinition) -> FormDefinition:
        orm = m.apply_form(FormDefinitionORM(), form)
        self._s.add(orm)
        await self._s.commit()
        await self._s.refresh(orm)
        return m.form_to_domain(orm)

    async def get(self, account_id: int, form_id: str) -> FormDefinition | None:
        res = await self._s.execute(
            select(FormDefinitionORM)
            .where(
                FormDefinitionORM.account_id == account_id,
                FormDefinitionORM.form_id == form_id,
            )
            .order_by(FormDefinitionORM.version.desc())
        )
        orm = res.scalars().first()
        return m.form_to_domain(orm) if orm else None

    async def list_for_account(self, account_id: int) -> list[FormDefinition]:
        res = await self._s.execute(
            select(FormDefinitionORM)
            .where(FormDefinitionORM.account_id == account_id)
            .order_by(FormDefinitionORM.id)
        )
        return [m.form_to_domain(o) for o in res.scalars().all()]

    async def update(self, form: FormDefinition) -> FormDefinition:
        orm = await self._s.get(FormDefinitionORM, form.id)
        if orm is None:
            raise ValueError(f"Formulaire {form.id} introuvable.")
        m.apply_form(orm, form)
        await self._s.commit()
        await self._s.refresh(orm)
        return m.form_to_domain(orm)


class SqlSessionRepo:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, session: LiveSession) -> LiveSession:
        orm = LiveSessionORM(
            id=session.id,
            account_id=session.account_id,
            form_id=session.form_id,
            statut=session.statut.value,
            cree_a=session.cree_a,
            expires_at=session.expires_at,
            practitioner_id=session.practitioner_id,
            nb_epellations=session.nb_epellations,
            nb_corrections=session.nb_corrections,
            mode=session.mode.value,
            voice=session.voice,
            sandbox=session.sandbox,
            ouverte_a=session.ouverte_a,
            terminee_a=session.terminee_a,
            audio_secondes=session.audio_secondes,
            consentement_methode=session.consentement_methode.value if session.consentement_methode else None,
            consentement_a=session.consentement_a,
            consentement_version=session.consentement_version,
        )
        self._s.add(orm)
        await self._s.commit()
        return session

    async def get(self, session_id: str) -> LiveSession | None:
        orm = await self._s.get(LiveSessionORM, session_id)
        return m.session_to_domain(orm) if orm else None

    async def update(self, session: LiveSession) -> LiveSession:
        orm = await self._s.get(LiveSessionORM, session.id)
        if orm is None:
            raise ValueError(f"Session {session.id} introuvable.")
        orm.statut = session.statut.value
        orm.expires_at = session.expires_at
        orm.nb_epellations = session.nb_epellations
        orm.nb_corrections = session.nb_corrections
        orm.ouverte_a = session.ouverte_a
        orm.terminee_a = session.terminee_a
        orm.audio_secondes = session.audio_secondes
        await self._s.commit()
        return session

    async def count_created_since(
        self, account_id: int, since: datetime, sandbox: bool | None = None
    ) -> int:
        q = select(func.count(LiveSessionORM.id)).where(
            LiveSessionORM.account_id == account_id, LiveSessionORM.cree_a >= since
        )
        if sandbox is not None:
            q = q.where(LiveSessionORM.sandbox == sandbox)
        return int((await self._s.execute(q)).scalar_one())

    async def count_open(
        self, account_id: int, now: datetime, active_window_s: int, sandbox: bool | None = None
    ) -> int:
        q = select(func.count(LiveSessionORM.id)).where(
            LiveSessionORM.account_id == account_id,
            true() if sandbox is None else LiveSessionORM.sandbox == sandbox,
            or_(
                and_(LiveSessionORM.statut == SessionStatus.PENDING.value,
                     LiveSessionORM.expires_at > now),
                and_(LiveSessionORM.statut == SessionStatus.ACTIVE.value,
                     LiveSessionORM.cree_a > now - timedelta(seconds=active_window_s)),
            ),
        )
        return int((await self._s.execute(q)).scalar_one())

    async def list_since(self, account_id: int, since: datetime) -> list[LiveSession]:
        q = (
            select(LiveSessionORM)
            .where(LiveSessionORM.account_id == account_id, LiveSessionORM.cree_a >= since)
            .order_by(LiveSessionORM.cree_a)
        )
        return [m.session_to_domain(o) for o in (await self._s.execute(q)).scalars().all()]

    async def list_recent(self, account_id: int, limit: int = 50) -> list[LiveSession]:
        q = (
            select(LiveSessionORM).where(LiveSessionORM.account_id == account_id)
            .order_by(LiveSessionORM.cree_a.desc()).limit(limit)
        )
        return [m.session_to_domain(o) for o in (await self._s.execute(q)).scalars().all()]

    async def practitioner_stats(self, account_id: int) -> list[dict]:
        q = (
            select(
                LiveSessionORM.practitioner_id,
                func.count(LiveSessionORM.id),
                func.coalesce(func.sum(LiveSessionORM.nb_epellations), 0),
                func.coalesce(func.sum(LiveSessionORM.nb_corrections), 0),
            )
            .where(LiveSessionORM.account_id == account_id)
            .where(LiveSessionORM.practitioner_id.is_not(None))
            .group_by(LiveSessionORM.practitioner_id)
            .order_by(LiveSessionORM.practitioner_id)
        )
        return [
            {"practitioner_id": p, "sessions": int(n), "epellations": int(e), "corrections": int(c)}
            for p, n, e, c in (await self._s.execute(q)).all()
        ]


class SqlAuditRepo:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, event: AuditEvent) -> AuditEvent:
        orm = AuditEventORM(
            account_id=event.account_id, action=event.action, acteur=event.acteur,
            cible=event.cible, details=dict(event.details), horodatage=event.horodatage,
        )
        self._s.add(orm)
        await self._s.commit()
        await self._s.refresh(orm)
        return m.audit_to_domain(orm)

    async def list_for_account(
        self, account_id: int, limit: int = 50, before_id: int | None = None
    ) -> list[AuditEvent]:
        q = select(AuditEventORM).where(AuditEventORM.account_id == account_id)
        if before_id is not None:
            q = q.where(AuditEventORM.id < before_id)
        q = q.order_by(AuditEventORM.id.desc()).limit(limit)
        return [m.audit_to_domain(o) for o in (await self._s.execute(q)).scalars().all()]


class SqlUsageRepo:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def record(self, usage: UsageRecord) -> UsageRecord:
        orm = UsageRecordORM(
            account_id=usage.account_id, endpoint=usage.endpoint, horodatage=usage.horodatage
        )
        self._s.add(orm)
        await self._s.commit()
        await self._s.refresh(orm)
        return m.usage_to_domain(orm)

    async def count_by_endpoint(self, account_id: int) -> dict[str, int]:
        res = await self._s.execute(
            select(UsageRecordORM.endpoint, func.count())
            .where(UsageRecordORM.account_id == account_id)
            .group_by(UsageRecordORM.endpoint)
        )
        return {endpoint: total for endpoint, total in res.all()}


class SqlWebhookEndpointRepo:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def _orm_for(self, account_id: int) -> WebhookEndpointORM | None:
        res = await self._s.execute(
            select(WebhookEndpointORM).where(WebhookEndpointORM.account_id == account_id)
        )
        return res.scalar_one_or_none()

    async def get_for_account(self, account_id: int) -> WebhookEndpoint | None:
        orm = await self._orm_for(account_id)
        return m.webhook_endpoint_to_domain(orm) if orm else None

    async def save(self, endpoint: WebhookEndpoint) -> WebhookEndpoint:
        """Crée ou remplace le webhook du compte (un seul par compte)."""
        orm = await self._orm_for(endpoint.account_id) or WebhookEndpointORM()
        m.apply_webhook_endpoint(orm, endpoint)
        self._s.add(orm)
        await self._s.commit()
        await self._s.refresh(orm)
        return m.webhook_endpoint_to_domain(orm)

    async def delete_for_account(self, account_id: int) -> None:
        orm = await self._orm_for(account_id)
        if orm is not None:
            await self._s.delete(orm)
            await self._s.commit()


class SqlWebhookDeliveryRepo:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, delivery: WebhookDelivery) -> WebhookDelivery:
        orm = m.apply_webhook_delivery(WebhookDeliveryORM(), delivery)
        self._s.add(orm)
        await self._s.commit()
        await self._s.refresh(orm)
        return m.webhook_delivery_to_domain(orm)

    async def get_by_event_id(self, event_id: str) -> WebhookDelivery | None:
        res = await self._s.execute(
            select(WebhookDeliveryORM).where(WebhookDeliveryORM.event_id == event_id)
        )
        orm = res.scalar_one_or_none()
        return m.webhook_delivery_to_domain(orm) if orm else None

    async def update(self, delivery: WebhookDelivery) -> WebhookDelivery:
        res = await self._s.execute(
            select(WebhookDeliveryORM).where(WebhookDeliveryORM.event_id == delivery.event_id)
        )
        orm = res.scalar_one_or_none()
        if orm is None:
            raise ValueError(f"Livraison {delivery.event_id} introuvable.")
        m.apply_webhook_delivery(orm, delivery)
        await self._s.commit()
        await self._s.refresh(orm)
        return m.webhook_delivery_to_domain(orm)

    async def list_for_account(self, account_id: int, limit: int = 50) -> list[WebhookDelivery]:
        res = await self._s.execute(
            select(WebhookDeliveryORM)
            .where(WebhookDeliveryORM.account_id == account_id)
            .order_by(WebhookDeliveryORM.id.desc())
            .limit(limit)
        )
        return [m.webhook_delivery_to_domain(o) for o in res.scalars().all()]

class SqlPractitionerTermRepo:
    """Lexique propre à chaque médecin (INNO-19.2)."""

    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def find(
        self, account_id: int, practitioner_id: str, term_norm: str
    ) -> PractitionerTerm | None:
        q = select(PractitionerTermORM).where(
            PractitionerTermORM.account_id == account_id,
            PractitionerTermORM.practitioner_id == practitioner_id,
            PractitionerTermORM.term_norm == term_norm,
        )
        orm = (await self._s.execute(q)).scalar_one_or_none()
        return m.practitioner_term_to_domain(orm) if orm else None

    async def get(self, account_id: int, term_id: int) -> PractitionerTerm | None:
        orm = await self._s.get(PractitionerTermORM, term_id)
        if orm is None or orm.account_id != account_id:
            return None
        return m.practitioner_term_to_domain(orm)

    async def add(self, term: PractitionerTerm) -> PractitionerTerm:
        from app.application.lexicon.practitioner import normalize_term

        orm = PractitionerTermORM(
            account_id=term.account_id, practitioner_id=term.practitioner_id, term=term.term,
            term_norm=normalize_term(term.term), domain=term.domain, source=term.source.value,
            statut=term.statut.value, occurrences=term.occurrences, cree_a=term.cree_a,
            maj_a=term.maj_a,
        )
        self._s.add(orm)
        await self._s.commit()
        term.id = orm.id
        return term

    async def update(self, term: PractitionerTerm) -> PractitionerTerm:
        orm = await self._s.get(PractitionerTermORM, term.id)
        if orm is None:
            raise ValueError(f"Terme {term.id} introuvable.")
        orm.statut = term.statut.value
        orm.occurrences = term.occurrences
        orm.maj_a = term.maj_a
        await self._s.commit()
        return term

    async def list(
        self,
        account_id: int,
        practitioner_id: str | None = None,
        statut: str | None = None,
        limit: int = 200,
    ) -> list[PractitionerTerm]:
        q = select(PractitionerTermORM).where(PractitionerTermORM.account_id == account_id)
        if practitioner_id is not None:
            q = q.where(PractitionerTermORM.practitioner_id == practitioner_id)
        if statut is not None:
            q = q.where(PractitionerTermORM.statut == statut)
        q = q.order_by(PractitionerTermORM.maj_a.desc()).limit(limit)
        return [m.practitioner_term_to_domain(o) for o in (await self._s.execute(q)).scalars()]
