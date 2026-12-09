"""Application des corrections finales (LIVE-15.2) — règles déterministes, testables.

Le correcteur (LLM) PROPOSE ; ce module DÉCIDE. Une proposition est rejetée si :
- le champ n'existe pas, ou la nouvelle valeur est vide, invalide pour le type du champ
  (entier, nombre, booléen, valeur d'énumération) ou identique à l'actuelle ;
- `ancienne` ne correspond pas à la valeur actuelle (proposition périmée) ;
- le champ est CONFIANT et la proposition n'est pas justifiée par la dictée :
  * « contradiction » : la nouvelle valeur doit être énoncée dans la dictée ;
  * « format » : mêmes nombres dans le même ordre ou un autre ordre (12/03/2024 →
    2024-03-12), sinon même exigence qu'une contradiction ;
  * « lexique » : simple correction d'orthographe (similarité ≥ 0,75).
Un champ non confiant accepte toute proposition valide. Une valeur corrigée devient CONFIANT.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import replace
from difflib import SequenceMatcher

from app.domain.entities import FieldCorrection, FieldValue, FormDefinition, FormField, FormState
from app.domain.value_objects import Confidence, FieldType

logger = logging.getLogger(__name__)

SIMILARITE_LEXIQUE_MIN = 0.75
_NOMBRES = re.compile(r"\d+(?:[.,]\d+)?")


def _norm(texte: object) -> str:
    t = unicodedata.normalize("NFD", str(texte).casefold())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[^\w\s.,]", " ", t)
    t = re.sub(r"(?<!\d)[.,]|[.,](?!\d)", " ", t)  # « . » et « , » gardés seulement dans 38,5
    return re.sub(r"\s+", " ", t).strip()


def _nombres(texte: object) -> list[float]:
    return [float(n.replace(",", ".")) for n in _NOMBRES.findall(str(texte))]


def coerce_value(field_: FormField, valeur: object) -> object:
    """Convertit la valeur proposée au type du champ ; ValueError si impossible."""
    if valeur is None or (isinstance(valeur, str) and not valeur.strip()):
        raise ValueError("valeur vide")
    t = field_.type
    if t is FieldType.INT:
        if isinstance(valeur, bool):
            raise ValueError("booléen pour un entier")
        nombre = float(str(valeur).replace(",", "."))
        if not nombre.is_integer():
            raise ValueError("entier attendu")
        return int(nombre)
    if t is FieldType.NUMBER:
        if isinstance(valeur, bool):
            raise ValueError("booléen pour un nombre")
        return float(str(valeur).replace(",", "."))
    if t is FieldType.BOOL:
        if isinstance(valeur, bool):
            return valeur
        v = _norm(valeur)
        if v in {"oui", "true", "yes", "vrai"}:
            return True
        if v in {"non", "false", "no", "faux"}:
            return False
        raise ValueError("booléen attendu")
    if t is FieldType.ENUM:
        for option in field_.enum_values:
            if _norm(option) == _norm(valeur):
                return option
        raise ValueError("valeur hors énumération")
    return str(valeur).strip()


def _enoncee(valeur: object, transcript: str) -> bool:
    """La valeur figure-t-elle dans la dictée ? (texte, ou nombres pour une valeur chiffrée)."""
    dictee = f" {_norm(transcript)} "
    if f" {_norm(valeur)} " in dictee:
        return True
    nombres = _nombres(valeur)
    if nombres and not re.sub(r"[\d\s.,]", "", _norm(valeur)):
        return all(n in _nombres(transcript) for n in nombres)
    return False


def _justifiee(c: FieldCorrection, actuelle: object, nouvelle: object, transcript: str) -> bool:
    if c.type == "lexique":
        ratio = SequenceMatcher(None, _norm(actuelle), _norm(nouvelle)).ratio()
        return ratio >= SIMILARITE_LEXIQUE_MIN
    if c.type == "format":
        anciens, nouveaux = _nombres(actuelle), _nombres(nouvelle)
        if anciens and sorted(anciens) == sorted(nouveaux):
            return True
    return _enoncee(nouvelle, transcript)


def _meme_valeur(a: object, b: object) -> bool:
    if a is None or b is None:
        return a is b
    return _norm(a) == _norm(b)


def apply_corrections(
    form: FormDefinition,
    state: FormState,
    proposals: list[FieldCorrection],
    transcript: str,
) -> tuple[FormState, list[FieldCorrection]]:
    """Applique les propositions acceptables ; rend le nouvel état et les corrections retenues."""
    champs = {f.name: f for f in form.fields}
    valeurs = dict(state.values)
    retenues: list[FieldCorrection] = []
    for c in proposals:
        field_ = champs.get(c.champ)
        if field_ is None:
            logger.info("Correction rejetée : champ inconnu %r", c.champ)
            continue
        try:
            nouvelle = coerce_value(field_, c.nouvelle)
        except (ValueError, TypeError) as exc:
            logger.info("Correction rejetée (%s) : %s", c.champ, exc)
            continue
        fv = valeurs.get(c.champ) or FieldValue()
        if c.ancienne is not None and not _meme_valeur(c.ancienne, fv.valeur):
            logger.info("Correction rejetée (%s) : ancienne valeur périmée", c.champ)
            continue
        if _meme_valeur(nouvelle, fv.valeur):
            continue
        if fv.confiance is Confidence.CONFIANT and not _justifiee(c, fv.valeur, nouvelle, transcript):
            logger.info("Correction rejetée (%s) : champ confiant non contredit", c.champ)
            continue
        valeurs[c.champ] = FieldValue(nouvelle, Confidence.CONFIANT, source_turn=fv.source_turn)
        retenues.append(replace(c, ancienne=fv.valeur, nouvelle=nouvelle))
    return FormState(values=valeurs), retenues


def corrections_to_dicts(corrections: list[FieldCorrection]) -> list[dict[str, object]]:
    """Sérialisation pour le client et le résultat final (`corrections[]`, LIVE-15.4)."""
    return [
        {
            "champ": c.champ,
            "ancienne": c.ancienne,
            "nouvelle": c.nouvelle,
            "type": c.type,
            "raison": c.raison,
        }
        for c in corrections
    ]
