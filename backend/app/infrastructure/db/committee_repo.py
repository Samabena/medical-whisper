"""Dépôt SQL du comité médical (OPS-25.4)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.entities import CommitteeDecision, CommitteeMember
from app.infrastructure.db.models import CommitteeDecisionORM, CommitteeMemberORM


def _membre(o: CommitteeMemberORM) -> CommitteeMember:
    return CommitteeMember(id=o.id, nom=o.nom, specialite=o.specialite, actif=o.actif, cree_a=o.cree_a)


def _avis(o: CommitteeDecisionORM) -> CommitteeDecision:
    return CommitteeDecision(
        id=o.id, referentiel=o.referentiel, version=o.version, member_id=o.member_id,
        approuve=o.approuve, commentaire=o.commentaire, saisi_par=o.saisi_par, horodatage=o.horodatage,
    )


class SqlCommitteeRepo:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add_member(self, member: CommitteeMember) -> CommitteeMember:
        orm = CommitteeMemberORM(nom=member.nom, specialite=member.specialite, actif=member.actif,
                                 cree_a=member.cree_a)
        self._s.add(orm)
        await self._s.commit()
        await self._s.refresh(orm)
        return _membre(orm)

    async def get_member(self, member_id: int) -> CommitteeMember | None:
        orm = await self._s.get(CommitteeMemberORM, member_id)
        return _membre(orm) if orm else None

    async def list_members(self) -> list[CommitteeMember]:
        q = select(CommitteeMemberORM).order_by(CommitteeMemberORM.id)
        return [_membre(o) for o in (await self._s.execute(q)).scalars().all()]

    async def update_member(self, member: CommitteeMember) -> CommitteeMember:
        orm = await self._s.get(CommitteeMemberORM, member.id)
        orm.nom, orm.specialite, orm.actif = member.nom, member.specialite, member.actif
        await self._s.commit()
        return _membre(orm)

    async def add_decision(self, decision: CommitteeDecision) -> CommitteeDecision:
        orm = CommitteeDecisionORM(
            referentiel=decision.referentiel, version=decision.version, member_id=decision.member_id,
            approuve=decision.approuve, commentaire=decision.commentaire, saisi_par=decision.saisi_par,
            horodatage=decision.horodatage,
        )
        self._s.add(orm)
        await self._s.commit()
        await self._s.refresh(orm)
        return _avis(orm)

    async def list_decisions(self, referentiel: str, version: str | None = None) -> list[CommitteeDecision]:
        q = select(CommitteeDecisionORM).where(CommitteeDecisionORM.referentiel == referentiel)
        if version is not None:
            q = q.where(CommitteeDecisionORM.version == version)
        q = q.order_by(CommitteeDecisionORM.horodatage, CommitteeDecisionORM.id)
        return [_avis(o) for o in (await self._s.execute(q)).scalars().all()]
