"""Export FHIR R4 (API-24.5) : formulaire → Questionnaire, dossier validé → QuestionnaireResponse.

Fonctions pures (aucune E/S) : la route d'intégration les appelle avec le formulaire, la
session et le résultat déjà chargés. La plateforme choisit le format à chaque appel
(`?format=fhir` ou `Accept: application/fhir+json`) ; le JSON Djeli reste le défaut.

Choix de correspondance :
- chaque champ devient un item (`linkId` = nom du champ, `text` = libellé), dans l'ordre du
  formulaire ; les champs non renseignés (« manquant » ou vides) n'ont pas de réponse ;
- types : string→string, text→text, date→date, int→integer, number→decimal, enum→open-choice
  (answerOption en Coding ; une valeur hors liste reste possible, en `valueString`),
  bool→boolean ;
- une valeur qui ne se convertit pas au type attendu (date dictée en clair, nombre en
  lettres) n'est pas perdue : la réponse n'a pas de valeur et porte le texte dicté dans
  l'extension standard `originalText` ; l'item est marqué `valeur-non-convertie` ;
- la confiance « incertain » est portée par une extension sur l'item (FHIR n'a pas de champ
  natif pour la confiance d'une saisie). Nos deux extensions sont décrites par
  `structure_definitions` : sans elles, un validateur FHIR refuse le dossier ;
- `authored` : fin de la session (moment de la validation vocale), sinon son ouverture ;
- le médecin n'est désigné que par son pseudonyme (`author.identifier`) : jamais un nom.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timezone
from urllib.parse import quote

from app.domain.entities import FormDefinition, FormField, LiveSession
from app.domain.value_objects import FieldType

FHIR_MEDIA_TYPE = "application/fhir+json"

_TYPES = {
    FieldType.STRING: "string",
    FieldType.TEXT: "text",
    FieldType.DATE: "date",
    FieldType.INT: "integer",
    FieldType.NUMBER: "decimal",
    FieldType.ENUM: "open-choice",
    FieldType.BOOL: "boolean",
}
ORIGINAL_TEXT = "http://hl7.org/fhir/StructureDefinition/originalText"
_DATE_FHIR = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")
_DATE_FR = re.compile(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$")
_VRAI = {"true", "oui", "yes", "vrai", "1", "o", "y"}
_FAUX = {"false", "non", "no", "faux", "0", "n"}


def _base(base_url: str) -> str:
    return base_url.rstrip("/")


def questionnaire_url(base_url: str, form_id: str) -> str:
    return f"{_base(base_url)}/fhir/Questionnaire/{quote(form_id, safe='')}"


def _fhir_id(form_id: str) -> str:
    """Identifiant FHIR : lettres ASCII, chiffres, « - » et « . », 64 caractères au plus."""
    return re.sub(r"[^A-Za-z0-9.-]", "-", form_id)[:64]


def _nom_machine(form_id: str) -> str:
    """`name` FHIR (règle que-0) : commence par une majuscule, puis lettres, chiffres ou « _ »."""
    nom = re.sub(r"[^A-Za-z0-9_]", "_", form_id)
    return (nom[0].upper() + nom[1:] if nom[:1].isalpha() else f"Q_{nom}")[:255]


def ext_url(base_url: str, nom: str) -> str:
    return f"{_base(base_url)}/fhir/StructureDefinition/{nom}"


def questionnaire(form: FormDefinition, base_url: str) -> dict:
    """Définition du formulaire en `Questionnaire` (référencée par les réponses)."""
    items = []
    for f in form.fields:
        item: dict = {"linkId": f.name, "text": f.label or f.name, "type": _TYPES[f.type]}
        if f.required:
            item["required"] = True
        if f.type is FieldType.ENUM:
            item["answerOption"] = [{"valueCoding": {"code": v, "display": v}} for v in f.enum_values]
        items.append(item)
    res: dict = {
        "resourceType": "Questionnaire",
        "id": _fhir_id(form.form_id),
        "url": questionnaire_url(base_url, form.form_id),
        "version": str(form.version),
        "name": _nom_machine(form.form_id),
        "title": form.titre,
        "status": "active",
        "item": items,
    }
    if form.langue is not None:
        res["language"] = form.langue.value
    return res


def _date(v: str) -> str | None:
    """Date FHIR, ou None si le texte n'est pas une date qui existe (31/02/1982)."""
    v = v.strip()
    try:
        if m := _DATE_FHIR.match(v):  # AAAA, AAAA-MM ou AAAA-MM-JJ
            date(int(m.group(1)), int(m.group(2) or 1), int(m.group(3) or 1))
            return v
        if m := _DATE_FR.match(v):  # 03/05/1982 → 1982-05-03 (ordre jour/mois, usage francophone)
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
    except ValueError:
        pass
    return None


def _instant(d: datetime) -> str:
    """Date et heure FHIR : fuseau obligatoire (SQLite rend des dates UTC sans fuseau)."""
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()


def _nombre(texte: str) -> float | None:
    try:
        n = float(texte.replace(",", "."))
    except ValueError:
        return None
    return n if math.isfinite(n) else None


def _reponse(field: FormField, valeur) -> tuple[dict | None, bool]:
    """Réponse FHIR d'une valeur (None si vide) ; le booléen dit si la conversion a échoué.

    Un item Djeli n'a qu'une réponse : une liste (« toux », « fièvre ») est réunie en un texte."""
    if isinstance(valeur, list):
        valeurs = [v for v in valeur if v is not None and v != ""]
        valeur = valeurs[0] if len(valeurs) == 1 else ", ".join(str(v).strip() for v in valeurs)
    texte = "" if valeur is None else str(valeur).strip()
    if not texte:
        return None, False
    t = field.type
    if t is FieldType.INT:
        n = None if isinstance(valeur, bool) else _nombre(texte)
        if n is not None and n.is_integer():
            return {"valueInteger": int(n)}, False
    elif t is FieldType.NUMBER:
        n = None if isinstance(valeur, bool) else _nombre(texte)
        if n is not None:
            return {"valueDecimal": n}, False
    elif t is FieldType.DATE:
        if d := _date(texte):
            return {"valueDate": d}, False
    elif t is FieldType.BOOL:
        if texte.lower() in _VRAI | _FAUX:
            return {"valueBoolean": texte.lower() in _VRAI}, False
    elif t is FieldType.ENUM:
        for option in field.enum_values:
            if option.strip().casefold() == texte.casefold():
                return {"valueCoding": {"code": option, "display": option}}, False
        return {"valueString": texte}, True  # permis par « open-choice »
    else:
        return {"valueString": texte}, False
    return {"extension": [{"url": ORIGINAL_TEXT, "valueString": texte}]}, True


def structure_definitions(base_url: str) -> list[dict]:
    """Définitions de nos deux extensions, à charger dans le validateur ou le serveur FHIR."""
    return [
        _extension(base_url, "confiance", "Confiance", "code",
                   "Confiance de la saisie vocale : « incertain » = valeur à relire."),
        _extension(base_url, "valeur-non-convertie", "ValeurNonConvertie", "boolean",
                   "La valeur dictée n'a pas pu être convertie au type du champ ; le texte dicté est conservé."),
    ]


def _extension(base_url: str, nom: str, name: str, type_valeur: str, description: str) -> dict:
    url = ext_url(base_url, nom)
    return {
        "resourceType": "StructureDefinition",
        "id": nom,
        "url": url,
        "version": "1.0.0",
        "name": name,
        "status": "active",
        "description": description,
        "fhirVersion": "4.0.1",
        "kind": "complex-type",
        "abstract": False,
        "context": [{"type": "element", "expression": "QuestionnaireResponse.item"}],
        "type": "Extension",
        "baseDefinition": "http://hl7.org/fhir/StructureDefinition/Extension",
        "derivation": "constraint",
        "differential": {"element": [
            {"id": "Extension", "path": "Extension", "short": description, "definition": description, "max": "1"},
            {"id": "Extension.extension", "path": "Extension.extension", "max": "0"},
            {"id": "Extension.url", "path": "Extension.url", "fixedUri": url},
            {"id": "Extension.value[x]", "path": "Extension.value[x]", "min": 1, "type": [{"code": type_valeur}]},
        ]},
    }

def questionnaire_response(
    form: FormDefinition,
    session: LiveSession,
    result: dict,
    base_url: str,
    authored: datetime | None = None,
) -> dict:
    """Dossier de la session en `QuestionnaireResponse` (statut, réponses, confiance)."""
    valeurs: dict = result.get("formulaire") or {}
    items = []
    for f in form.fields:
        fv = valeurs.get(f.name)
        if not isinstance(fv, dict):  # valeur nue (ancien format) : tenue pour confiante
            fv = {"valeur": fv, "confiance": "confiant"}
        if fv.get("confiance") == "manquant":
            continue
        reponse, echec = _reponse(f, fv.get("valeur"))
        if reponse is None:
            continue
        item: dict = {"linkId": f.name, "text": f.label or f.name, "answer": [reponse]}
        extensions = []
        if fv.get("confiance") == "incertain":
            extensions.append({"url": ext_url(base_url, "confiance"), "valueCode": "incertain"})
        if echec:
            extensions.append({"url": ext_url(base_url, "valeur-non-convertie"), "valueBoolean": True})
        if extensions:
            item["extension"] = extensions
        items.append(item)

    res: dict = {
        "resourceType": "QuestionnaireResponse",
        "id": session.id,
        "identifier": {"system": f"{_base(base_url)}/fhir/sessions", "value": session.id},
        "questionnaire": f"{questionnaire_url(base_url, form.form_id)}|{form.version}",
        # « termine » = validé à la voix par le médecin ; sinon dossier incomplet ou non validé.
        "status": "completed" if result.get("statut") == "termine" else "in-progress",
        "authored": _instant(authored or session.cree_a),
    }
    if items:  # FHIR interdit les tableaux vides
        res["item"] = items
    if session.practitioner_id:
        res["author"] = {"identifier": {
            "system": f"{_base(base_url)}/fhir/practitioners", "value": session.practitioner_id,
        }}
    langue = form.langue.value if form.langue is not None else None
    if langue:
        res["language"] = langue
    return res
