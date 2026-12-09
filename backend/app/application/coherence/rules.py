"""Alertes de cohérence (INNO-19.3) — étapes 1 et 2, règles déterministes.

Étape 1 : table de référence (constantes impossibles, dates impossibles).
Étape 2 : contradictions internes (allergie ↔ classe thérapeutique prescrite, doublon).
Le LLM n'intervient que sur le TEXTE LIBRE (port `FreeTextCoherencePort`, optionnel).
Étape 3 (doses) : hors périmètre, elle attend un avis réglementaire.

Une alerte n'est jamais une correction : elle est annoncée au récapitulatif puis marquée
« confirmee » (le médecin a validé malgré elle) ou « corrigee » (la valeur a changé).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Iterable

from app.application.coherence import reference as ref
from app.domain.entities import FieldValue, FormDefinition, FormField, FormState
from app.domain.value_objects import FieldType, Language

A_VERIFIER, CONFIRMEE, CORRIGEE = "a_verifier", "confirmee", "corrigee"


@dataclass(frozen=True)
class CoherenceAlert:
    code: str                       # constante_impossible, date_impossible, allergie, doublon…
    champs: tuple[str, ...]
    message: str
    severite: str = "attention"     # critique | attention
    statut: str = A_VERIFIER
    reference: str = field(default_factory=ref.reference_status)

    @property
    def key(self) -> str:
        return f"{self.code}:{','.join(sorted(self.champs))}"

    def to_dict(self) -> dict:
        return {
            "code": self.code, "champs": list(self.champs), "message": self.message,
            "severite": self.severite, "statut": self.statut, "reference": self.reference,
        }


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFD", (text or "").casefold())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t.replace("_", " ")).strip()


def _texte_champ(f: FormField) -> str:
    return _norm(f"{f.name} {f.label} {f.description}")


def _nombre(valeur: object) -> float | None:
    if isinstance(valeur, bool):
        return None
    if isinstance(valeur, (int, float)):
        return float(valeur)
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(valeur or ""))
    return float(m.group().replace(",", ".")) if m else None


def _fmt(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else str(x).replace(".", ",")


def _date(valeur: object) -> date | None:
    if isinstance(valeur, datetime):
        return valeur.date()
    if isinstance(valeur, date):
        return valeur
    try:
        return date.fromisoformat(str(valeur)[:10])
    except ValueError:
        return None


# --- Étape 1 : table de référence --------------------------------------------------------
def check_reference(form: FormDefinition, state: FormState, today: date) -> list[CoherenceAlert]:
    alertes: list[CoherenceAlert] = []
    for f in form.fields:
        fv = state.values.get(f.name)
        if fv is None or fv.valeur in (None, ""):
            continue
        texte = _texte_champ(f)
        if f.type is FieldType.DATE:
            alertes += _check_date(f, fv, texte, today)
            continue
        if re.search(ref.TENSION, texte) and isinstance(fv.valeur, str) and "/" in fv.valeur:
            alertes += _check_tension(f, fv.valeur)
            continue
        for c in ref.CONSTANTES:
            if re.search(c.motif, texte):
                x = _nombre(fv.valeur)
                if x is not None and not (c.minimum <= x <= c.maximum):
                    alertes.append(CoherenceAlert(
                        "constante_impossible", (f.name,),
                        f"{f.label} à {_fmt(x)} {c.unite} : valeur hors des limites plausibles "
                        f"({_fmt(c.minimum)} à {_fmt(c.maximum)} {c.unite}).",
                        severite="critique",
                    ))
                break
    alertes += _check_systolique_diastolique(form, state)
    return alertes


def _check_date(f: FormField, fv: FieldValue, texte: str, today: date) -> list[CoherenceAlert]:
    d = _date(fv.valeur)
    if d is None:
        return []
    if d.year < ref.ANNEE_MIN:
        return [CoherenceAlert("date_impossible", (f.name,),
                               f"{f.label} : {d.isoformat()} est antérieure à {ref.ANNEE_MIN}.",
                               severite="critique")]
    if (re.search(ref.DATES_PASSEES, texte) or re.search(ref.DATES_PAS_FUTURES, texte)) and d > today:
        return [CoherenceAlert("date_impossible", (f.name,),
                               f"{f.label} : {d.isoformat()} est dans le futur.", severite="critique")]
    return []


def _check_tension(f: FormField, valeur: str) -> list[CoherenceAlert]:
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*/\s*(\d+(?:[.,]\d+)?)", valeur)
    if not m:
        return []
    tas, tad = (float(g.replace(",", ".")) for g in m.groups())
    if tas <= 30 and tad <= 20:  # dictée en cmHg (« 12/8 »)
        tas, tad = tas * 10, tad * 10
    if tas <= tad:
        return [CoherenceAlert("tension_incoherente", (f.name,),
                               f"{f.label} {valeur} : la systolique n'est pas supérieure à la diastolique.",
                               severite="critique")]
    if not (50 <= tas <= 280 and 20 <= tad <= 180):
        return [CoherenceAlert("constante_impossible", (f.name,),
                               f"{f.label} {valeur} : valeur hors des limites plausibles.",
                               severite="critique")]
    return []


def _check_systolique_diastolique(form: FormDefinition, state: FormState) -> list[CoherenceAlert]:
    tas = tad = None
    for f in form.fields:
        texte = _texte_champ(f)
        fv = state.values.get(f.name)
        if fv is None:
            continue
        if re.search(r"\b(systol\w*|tas|pas)\b", texte):
            tas = (f, _nombre(fv.valeur))
        elif re.search(r"\b(diastol\w*|tad|pad)\b", texte):
            tad = (f, _nombre(fv.valeur))
    if tas and tad and tas[1] is not None and tad[1] is not None and tas[1] <= tad[1]:
        return [CoherenceAlert("tension_incoherente", (tas[0].name, tad[0].name),
                               "La systolique n'est pas supérieure à la diastolique.",
                               severite="critique")]
    return []


# --- Étape 2 : contradictions internes ---------------------------------------------------
def _molecules(texte: str) -> list[str]:
    """Molécules citées (DCI ou nom commercial), dans l'ordre, normalisées en DCI."""
    norm = _norm(texte)
    trouvees: dict[int, str] = {}  # une position = une molécule (graphies avec/sans accent)
    for nom, dci in ref.DCI.items():
        for m in re.finditer(rf"(?<![a-z]){re.escape(_norm(nom))}(?![a-z])", norm):
            trouvees.setdefault(m.start(), dci)
    return [trouvees[k] for k in sorted(trouvees)]


def _classes(texte: str) -> set[str]:
    norm = _norm(texte)
    return {
        classe for classe, membres in ref.CLASSES.items()
        if any(re.search(rf"(?<![a-z]){re.escape(_norm(m))}", norm) for m in membres)
    }


def check_internal(form: FormDefinition, state: FormState) -> list[CoherenceAlert]:
    allergies: list[tuple[FormField, str]] = []
    traitements: list[tuple[FormField, str]] = []
    for f in form.fields:
        fv = state.values.get(f.name)
        if fv is None or not isinstance(fv.valeur, str) or not fv.valeur.strip():
            continue
        texte = _texte_champ(f)
        if re.search(ref.ALLERGIE, texte):
            allergies.append((f, fv.valeur))
        elif re.search(ref.TRAITEMENT, texte):
            traitements.append((f, fv.valeur))
    alertes: list[CoherenceAlert] = []
    for fa, allergie in allergies:
        if re.fullmatch(r"\s*(aucune?|rien|non|neant|pas d'allergie\w*|ras)\s*\.?", _norm(allergie)):
            continue
        classes_allergie = _classes(allergie)
        for ft, traitement in traitements:
            for classe in sorted(classes_allergie & _classes(traitement)):
                alertes.append(CoherenceAlert(
                    "allergie_classe", (fa.name, ft.name),
                    f"Allergie déclarée ({allergie}) et {classe} prescrit(e) ({traitement}).",
                ))
    vues: dict[str, str] = {}
    for ft, traitement in traitements:
        for dci in _molecules(traitement):
            if dci in vues:
                champs = tuple(dict.fromkeys((vues[dci], ft.name)))
                alerte = CoherenceAlert("doublon", champs, f"{dci.capitalize()} prescrit deux fois.")
                if alerte.key not in {a.key for a in alertes}:
                    alertes.append(alerte)
            else:
                vues[dci] = ft.name
    return alertes


def check_rules(form: FormDefinition, state: FormState, today: date | None = None) -> list[CoherenceAlert]:
    """Étapes 1 et 2 (déterministes), dédoublonnées par clé."""
    alertes: dict[str, CoherenceAlert] = {}
    for a in check_reference(form, state, today or date.today()) + check_internal(form, state):
        alertes.setdefault(a.key, a)
    return list(alertes.values())


def reconcile(announced: Iterable[CoherenceAlert], current: Iterable[CoherenceAlert]) -> list[CoherenceAlert]:
    """Au `final` : alerte annoncée encore présente → confirmée ; disparue → corrigée."""
    actuelles = {a.key: a for a in current}
    resultat: list[CoherenceAlert] = []
    for a in announced:
        encore = actuelles.pop(a.key, None)
        resultat.append(replace(encore, statut=CONFIRMEE) if encore else replace(a, statut=CORRIGEE))
    resultat += list(actuelles.values())  # apparues après le récap : restent à vérifier
    return resultat


def build_alerts_notice(alerts: Iterable[CoherenceAlert], language: Language) -> str:
    """Annonce au récapitulatif (au plus 3 alertes, les critiques d'abord)."""
    liste = sorted(alerts, key=lambda a: a.severite != "critique")[:3]
    if not liste:
        return ""
    if language is Language.EN:
        return "Please check: " + " ".join(a.message for a in liste)
    return "Point à vérifier : " + " ".join(a.message for a in liste) if len(liste) == 1 else (
        "Points à vérifier : " + " ".join(a.message for a in liste)
    )
