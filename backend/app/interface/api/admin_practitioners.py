"""API admin — lexique propre à chaque médecin (INNO-19.2). Protégé par require_admin.

Les médecins ne sont connus que par leur pseudonyme ; aucun terme ne désigne une personne
(domaine « noms » interdit, champs d'identité filtrés). Un terme saisi ici est validé d'office ;
ceux proposés par les sessions attendent une validation avant d'être utilisés.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.application.lexicon.practitioner import PractitionerLexicon
from app.application.ports.repositories import SessionRepo
from app.domain.entities import PractitionerTerm
from app.domain.value_objects import PRACTITIONER_DOMAINS, TermSource, TermStatus
from app.interface import deps

router = APIRouter(
    prefix="/admin/api", tags=["Admin · Lexique des médecins"],
    dependencies=[Depends(deps.require_admin)],
)


class TermIn(BaseModel):
    practitioner_id: str
    term: str
    domain: str


class TermOut(BaseModel):
    id: int
    practitioner_id: str
    term: str
    domain: str
    source: TermSource
    statut: TermStatus
    occurrences: int
    cree_a: datetime
    maj_a: datetime


class PractitionerStatsOut(BaseModel):
    practitioner_id: str
    sessions: int
    epellations: int
    corrections: int


def _out(t: PractitionerTerm) -> TermOut:
    return TermOut(
        id=t.id or 0, practitioner_id=t.practitioner_id, term=t.term, domain=t.domain,
        source=t.source, statut=t.statut, occurrences=t.occurrences, cree_a=t.cree_a, maj_a=t.maj_a,
    )


@router.get("/practitioner-domains")
async def domaines() -> list[str]:
    return list(PRACTITIONER_DOMAINS)


@router.get("/accounts/{account_id}/practitioner-terms", response_model=list[TermOut])
async def lister_termes(
    account_id: int,
    practitioner_id: str | None = Query(None),
    statut: TermStatus | None = Query(None),
    uc: PractitionerLexicon = Depends(deps.practitioner_lexicon),
):
    return [_out(t) for t in await uc.list(account_id, practitioner_id, statut)]


@router.post("/accounts/{account_id}/practitioner-terms", status_code=201, response_model=TermOut)
async def ajouter_terme(
    account_id: int, body: TermIn, uc: PractitionerLexicon = Depends(deps.practitioner_lexicon)
):
    t = await uc.propose(
        account_id, body.practitioner_id, body.term, source=TermSource.ADMIN, domain=body.domain
    )
    return _out(t)


@router.post("/accounts/{account_id}/practitioner-terms/{term_id}/validate", response_model=TermOut)
async def valider_terme(
    account_id: int, term_id: int, uc: PractitionerLexicon = Depends(deps.practitioner_lexicon)
):
    return _out(await uc.set_status(account_id, term_id, TermStatus.VALIDE))


@router.post("/accounts/{account_id}/practitioner-terms/{term_id}/reject", response_model=TermOut)
async def rejeter_terme(
    account_id: int, term_id: int, uc: PractitionerLexicon = Depends(deps.practitioner_lexicon)
):
    return _out(await uc.set_status(account_id, term_id, TermStatus.REJETE))


@router.get("/accounts/{account_id}/practitioners/stats", response_model=list[PractitionerStatsOut])
async def statistiques(account_id: int, sessions: SessionRepo = Depends(deps.session_repo)):
    """Épellations et corrections par médecin (indicateur de la qualité de reconnaissance)."""
    return await sessions.practitioner_stats(account_id)
