"""Comité médical : validation de la table des alertes et du lexique (OPS-25.4).

Chaque référentiel a une **version = empreinte de son contenu** (SHA-256 tronqué) : la moindre
modification d'une borne, d'une molécule ou d'un terme crée une nouvelle version, qui doit
être revalidée. Une version est **validée** quand `requis` médecins actifs (3 par défaut)
l'ont approuvée et qu'aucun médecin actif ne l'a refusée (le dernier avis de chacun fait foi).

Le statut est partagé avec le moteur d'alertes (`reference` de chaque alerte) et, en données
réelles, une table d'alertes non validée n'est pas utilisée.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict

from app.application.coherence import reference as ref
from app.application.ports.committee import CommitteeRepo
from app.domain.entities import CommitteeDecision, CommitteeMember
from app.domain.errors import ConflictError, NotFoundError, ValidationError

ALERTES = "alertes"
LEXIQUE = "lexique"
REFERENTIELS = (ALERTES, LEXIQUE)

VALIDEE, EN_REVUE, REFUSEE, BROUILLON = "validee", "en_revue", "refusee", "brouillon"

# Statut en mémoire des versions EN SERVICE, lu par le moteur d'alertes (un seul processus) ;
# rechargé au démarrage et après chaque avis.
_STATUTS: dict[str, str] = {ALERTES: BROUILLON, LEXIQUE: BROUILLON}


def statut_en_service(referentiel: str) -> str:
    return _STATUTS.get(referentiel, BROUILLON)


def _empreinte(contenu) -> str:
    brut = json.dumps(contenu, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(brut.encode("utf-8")).hexdigest()[:16]


def contenu_alertes() -> dict:
    """Ce que le comité relit : bornes, motifs de dates, classes et équivalences de molécules."""
    return {
        "constantes": [asdict(c) for c in ref.CONSTANTES],
        "tension": ref.TENSION,
        "dates_passees": ref.DATES_PASSEES,
        "dates_pas_futures": ref.DATES_PAS_FUTURES,
        "annee_min": ref.ANNEE_MIN,
        "classes": {k: list(v) for k, v in ref.CLASSES.items()},
        "dci": dict(ref.DCI),
        "allergie": ref.ALLERGIE,
        "traitement": ref.TRAITEMENT,
    }


def contenu_lexique(lexicon) -> dict:
    """Entrées par domaine, dans l'ordre des fichiers (l'ordre = priorité pour la reconnaissance)."""
    domaines: dict[str, list[dict]] = {}
    for e in lexicon.entries:
        domaines.setdefault(e.domain, []).append(
            {"terme": e.term, "type": e.type, "code": e.code, "sens": e.expansion, "source": e.source}
        )
    return {"domaines": domaines, "total": len(lexicon.entries)}


def version_de(contenu: dict) -> str:
    return _empreinte(contenu)


def etat(decisions: list[CommitteeDecision], membres: list[CommitteeMember], requis: int) -> dict:
    """Statut d'UNE version : dernier avis de chaque médecin ACTIF."""
    actifs = {m.id: m for m in membres if m.actif}
    dernier: dict[int, CommitteeDecision] = {}
    for d in sorted(decisions, key=lambda d: (d.horodatage, d.id or 0)):
        if d.member_id in actifs:
            dernier[d.member_id] = d
    approbations = [d for d in dernier.values() if d.approuve]
    refus = [d for d in dernier.values() if not d.approuve]
    if refus:
        statut = REFUSEE
    elif len(approbations) >= requis:
        statut = VALIDEE
    elif dernier:
        statut = EN_REVUE
    else:
        statut = BROUILLON
    return {
        "statut": statut, "approbations": len(approbations), "refus": len(refus), "requis": requis,
        "avis": [
            {"medecin": actifs[d.member_id].nom, "member_id": d.member_id, "approuve": d.approuve,
             "commentaire": d.commentaire, "le": d.horodatage.isoformat(), "saisi_par": d.saisi_par}
            for d in sorted(dernier.values(), key=lambda d: d.horodatage)
        ],
    }


class MedicalCommittee:
    def __init__(self, repo: CommitteeRepo, lexicon, requis: int = 3) -> None:
        self._repo = repo
        self._lexicon = lexicon
        self._requis = requis

    def contenu(self, referentiel: str) -> dict:
        if referentiel == ALERTES:
            return contenu_alertes()
        if referentiel == LEXIQUE:
            return contenu_lexique(self._lexicon)
        raise NotFoundError(f"Référentiel {referentiel!r} inconnu (alertes ou lexique).")

    def version(self, referentiel: str) -> str:
        return version_de(self.contenu(referentiel))

    async def etat_courant(self, referentiel: str) -> dict:
        version = self.version(referentiel)
        decisions = await self._repo.list_decisions(referentiel, version)
        return {"referentiel": referentiel, "version": version,
                **etat(decisions, await self._repo.list_members(), self._requis)}

    async def rafraichir(self) -> dict[str, str]:
        """Recalcule le statut des versions en service (démarrage, après un avis)."""
        for r in REFERENTIELS:
            _STATUTS[r] = (await self.etat_courant(r))["statut"]
        return dict(_STATUTS)

    async def ajouter_membre(self, nom: str, specialite: str = "") -> CommitteeMember:
        return await self._repo.add_member(CommitteeMember(nom=nom, specialite=specialite.strip()))

    async def activer(self, member_id: int, actif: bool) -> CommitteeMember:
        membre = await self._repo.get_member(member_id)
        if membre is None:
            raise NotFoundError("Médecin du comité introuvable.")
        membre.actif = actif
        membre = await self._repo.update_member(membre)
        await self.rafraichir()  # un départ peut faire perdre la validation
        return membre

    async def consigner(
        self, referentiel: str, version: str, member_id: int, approuve: bool,
        commentaire: str = "", saisi_par: str = "",
    ) -> dict:
        courante = self.version(referentiel)
        if version != courante:
            raise ConflictError(
                f"La version {version} n'est plus celle en service ({courante}) : relisez le contenu actuel."
            )
        membre = await self._repo.get_member(member_id)
        if membre is None or not membre.actif:
            raise NotFoundError("Médecin du comité introuvable ou inactif.")
        commentaire = (commentaire or "").strip()
        if not approuve and not commentaire:
            raise ValidationError("Un refus doit être motivé (commentaire).")
        await self._repo.add_decision(CommitteeDecision(
            referentiel=referentiel, version=version, member_id=member_id, approuve=approuve,
            commentaire=commentaire[:2000], saisi_par=saisi_par,
        ))
        await self.rafraichir()
        return await self.etat_courant(referentiel)
