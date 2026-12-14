"""Admin — comité médical (OPS-25.4).

- GET   /admin/api/committee                              → médecins + état des deux référentiels.
- POST  /admin/api/committee/members                      → ajoute un médecin.
- PATCH /admin/api/committee/members/{id}                 → active / désactive.
- GET   /admin/api/committee/referentiels/{ref}           → contenu à relire + version + état.
- POST  /admin/api/committee/referentiels/{ref}/decisions → consigne l'avis d'un médecin.

Les médecins n'ont pas de compte : l'administrateur consigne leur avis (après la réunion ou
sur leur retour écrit) ; son identité est gardée avec l'avis.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.application.committee import REFERENTIELS, MedicalCommittee
from app.interface import deps

router = APIRouter(prefix="/admin/api/committee", tags=["Admin"])


class MembreRequete(BaseModel):
    nom: str = Field(min_length=1, max_length=120)
    specialite: str = Field("", max_length=120)


class ActifRequete(BaseModel):
    actif: bool


class AvisRequete(BaseModel):
    version: str = Field(description="Version relue (empreinte) : refusée si elle a changé depuis.")
    member_id: int
    approuve: bool
    commentaire: str = Field("", max_length=2000)


def _membre(m) -> dict:
    return {"id": m.id, "nom": m.nom, "specialite": m.specialite, "actif": m.actif,
            "cree_a": m.cree_a.isoformat()}


@router.get("")
async def comite(
    _: str = Depends(deps.require_admin), uc: MedicalCommittee = Depends(deps.medical_committee),
) -> dict:
    return {
        "membres": [_membre(m) for m in await uc._repo.list_members()],
        "referentiels": [await uc.etat_courant(r) for r in REFERENTIELS],
    }


@router.post("/members", status_code=201)
async def ajouter_membre(
    body: MembreRequete,
    _: str = Depends(deps.require_admin), uc: MedicalCommittee = Depends(deps.medical_committee),
) -> dict:
    return _membre(await uc.ajouter_membre(body.nom, body.specialite))


@router.patch("/members/{member_id}")
async def activer_membre(
    member_id: int, body: ActifRequete,
    _: str = Depends(deps.require_admin), uc: MedicalCommittee = Depends(deps.medical_committee),
) -> dict:
    return _membre(await uc.activer(member_id, body.actif))


@router.get("/referentiels/{referentiel}")
async def referentiel(
    referentiel: str,
    _: str = Depends(deps.require_admin), uc: MedicalCommittee = Depends(deps.medical_committee),
) -> dict:
    contenu = uc.contenu(referentiel)  # 404 si inconnu
    return {**await uc.etat_courant(referentiel), "contenu": contenu}


@router.post("/referentiels/{referentiel}/decisions")
async def consigner_avis(
    referentiel: str, body: AvisRequete,
    admin: str = Depends(deps.require_admin), uc: MedicalCommittee = Depends(deps.medical_committee),
) -> dict:
    return await uc.consigner(referentiel, body.version, body.member_id, body.approuve,
                              body.commentaire, saisi_par=admin)
