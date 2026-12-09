"""Lexique propre à chaque médecin (INNO-19.2).

Un médecin dicte souvent les mêmes molécules, abréviations ou diagnostics ; ce qu'il a dû
épeler ou ce que la correction finale a rectifié lui est PROPOSÉ comme terme de son lexique.
Une fois VALIDÉ (admin), le terme biaise la reconnaissance (hotwords) et la recherche
phonétique de ses sessions suivantes.

Garde-fous (donnée de santé) :
- le médecin n'est connu que par un PSEUDONYME (`validate_practitioner_id`) ;
- aucun terme ne vient d'un champ d'IDENTITÉ du patient (nom, prénom, naissance, adresse…) ;
- un terme égal à une valeur d'identité du patient en cours est refusé ;
- le domaine « noms » est interdit (`PractitionerTerm`) ;
- validation obligatoire : un terme proposé n'est jamais utilisé avant d'être validé.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from typing import Iterable

from app.application.forms.prompt_builder import field_domains
from app.application.ports.repositories import PractitionerTermRepo
from app.domain.entities import FieldValue, FormDefinition, FormField, PractitionerTerm
from app.domain.errors import NotFoundError, ValidationError
from app.domain.value_objects import (
    PRACTITIONER_DOMAINS,
    LexiconEntry,
    TermSource,
    TermStatus,
)

_IDENTITE = re.compile(
    r"\b(nom|prenom|patronyme|name|naissance|birth|ne le|age|adresse|address|domicile|"
    r"telephone|phone|tel|portable|mobile|email|courriel|mail|identifiant|id patient|matricule|"
    r"cni|passeport|carte|numero|dossier|ipp|nir|securite sociale|assure|quartier|ville|"
    r"commune|village|contact|personne a prevenir|tuteur|parent|pere|mere|conjoint|employeur)"
)


class IdentityTermRefused(ValidationError):
    """Terme refusé : il désigne ou pourrait désigner le patient."""

    code = "identite_refusee"


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFD", (text or "").casefold())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' -]", " ", t)).strip()


def is_identity_field(f: FormField) -> bool:
    """Champ d'identité ou de coordonnées du patient : jamais source du lexique."""
    return bool(_IDENTITE.search(_norm(f"{f.name.replace('_', ' ')} {f.label} {f.description}")))


def identity_values(form: FormDefinition, values: dict[str, FieldValue]) -> list[str]:
    """Valeurs des champs d'identité de la session en cours (pour les refuser au lexique)."""
    champs = {f.name: f for f in form.fields}
    return [
        str(fv.valeur) for nom, fv in values.items()
        if fv.valeur not in (None, "") and nom in champs and is_identity_field(champs[nom])
    ]


class PractitionerLexicon:
    def __init__(self, repo: PractitionerTermRepo) -> None:
        self._repo = repo

    async def propose(
        self,
        account_id: int,
        practitioner_id: str | None,
        term: str,
        *,
        source: TermSource,
        field: FormField | None = None,
        domain: str | None = None,
        forbidden_values: Iterable[str] = (),
    ) -> PractitionerTerm | None:
        """Ajoute (ou recompte) un terme. Saisi par l'admin = validé ; sinon « proposé »."""
        if not practitioner_id:
            return None
        if field is not None and is_identity_field(field):
            raise IdentityTermRefused(
                f"Le champ {field.label!r} concerne l'identité du patient : jamais dans le lexique."
            )
        if _norm(term) in {_norm(v) for v in forbidden_values if v}:
            raise IdentityTermRefused("Ce terme est une donnée d'identité du patient en cours.")
        if domain is None and field is not None:
            domain = next((d for d in field_domains(field) if d in PRACTITIONER_DOMAINS), None)
        if domain is None:
            raise ValidationError("Domaine du terme inconnu : médicament, diagnostic, acte…")
        maintenant = datetime.now(tz=timezone.utc)
        existant = await self._repo.find(account_id, practitioner_id, _norm(term))
        if existant is not None:
            existant.occurrences += 1
            if source is TermSource.ADMIN:
                existant.statut = TermStatus.VALIDE
            existant.maj_a = maintenant
            return await self._repo.update(existant)
        statut = TermStatus.VALIDE if source is TermSource.ADMIN else TermStatus.PROPOSE
        return await self._repo.add(PractitionerTerm(
            account_id=account_id, practitioner_id=practitioner_id, term=term, domain=domain,
            source=source, statut=statut, cree_a=maintenant, maj_a=maintenant,
        ))

    async def set_status(self, account_id: int, term_id: int, statut: TermStatus) -> PractitionerTerm:
        t = await self._repo.get(account_id, term_id)
        if t is None:
            raise NotFoundError(f"Terme {term_id} introuvable.")
        t.statut = statut
        t.maj_a = datetime.now(tz=timezone.utc)
        return await self._repo.update(t)

    async def list(
        self, account_id: int, practitioner_id: str | None = None, statut: TermStatus | None = None
    ) -> list[PractitionerTerm]:
        return await self._repo.list(account_id, practitioner_id, statut.value if statut else None)

    async def validated_entries(self, account_id: int, practitioner_id: str | None) -> list[LexiconEntry]:
        """Termes VALIDÉS du médecin, au format du lexique (hotwords, recherche phonétique)."""
        if not practitioner_id:
            return []
        termes = await self._repo.list(account_id, practitioner_id, TermStatus.VALIDE.value)
        return [
            LexiconEntry(t.term, t.domain, type="praticien", source=f"praticien:{t.source.value}")
            for t in termes
        ]


def normalize_term(term: str) -> str:
    """Clé d'unicité d'un terme (casse, accents et ponctuation ignorés)."""
    return _norm(term)
