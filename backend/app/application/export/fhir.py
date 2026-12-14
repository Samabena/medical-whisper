"""Export FHIR R4 (API-24.5) : formulaire → Questionnaire, dossier validé → QuestionnaireResponse.

Fonctions pures (aucune E/S) : la route d'intégration les appelle avec le formulaire, la
session et le résultat déjà chargés. La plateforme choisit le format à chaque appel
(`?format=fhir` ou `Accept: application/fhir+json`) ; le JSON Djeli reste le défaut.

Choix de correspondance :
- chaque champ devient un item (`linkId` = nom du champ, `text` = libellé), dans l'ordre du
  formulaire ; les champs non renseignés (« manquant » ou vides) n'ont pas de réponse ;
- types : string→string, text→text, date→date, int→integer, number→decimal, enum→choice
  (answerOption en Coding), bool→boolean ;
- une valeur qui ne se convertit pas au type attendu (date dictée en clair, nombre en
  lettres) est rendue en `valueString` et marquée, plutôt que perdue ;
- la confiance « incertain » est portée par une extension sur l'item (FHIR n'a pas de champ
  natif pour la confiance d'une saisie) ;
- `authored` : fin de la session (moment de la validation vocale), sinon son ouverture ;
- le médecin n'est désigné que par son pseudonyme (`author.identifier`) : jamais un nom.
"""

from __future__ import annotations

import re
from datetime import datetime

from app.domain.entities import FormDefinition, LiveSession
from app.domain.value_objects import FieldType

FHIR_MEDIA_TYPE = "application/fhir+json"

_TYPES = {
    FieldType.STRING: "string",
    FieldType.TEXT: "text",
    FieldType.DATE: "date",
    FieldType.INT: "integer",
    FieldType.NUMBER: "decimal",
    FieldType.ENUM: "choice",
    FieldType.BOOL: "boolean",
}
_DATE_FHIR = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?$")
_DATE_FR = re.compile(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$")
_VRAI = {"true", "oui", "yes", "vrai", "1", "o", "y"}
_FAUX = {"false", "non", "no", "faux", "0", "n"}


def _base(base_url: str) -> str:
    return base_url.rstrip("/")


def questionnaire_url(base_url: str, form_id: str) -> str:
    return f"{_base(base_url)}/fhir/Questionnaire/{form_id}"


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
        "id": form.form_id,
        "url": questionnaire_url(base_url, form.form_id),
        "version": str(form.version),
        "name": re.sub(r"[^A-Za-z0-9_]", "_", form.form_id),
        "title": form.titre,
        "status": "active",
        "item": items,
    }
    if form.langue is not None:
        res["language"] = form.langue.value
    return res


def _date(v: str) -> str | None:
    v = v.strip()
    if _DATE_FHIR.match(v):
        return v
    m = _DATE_FR.match(v)  # 03/05/1982 → 1982-05-03 (ordre jour/mois, usage francophone)
    if m:
        j, mo, a = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= j <= 31:
            return f"{a:04d}-{mo:02d}-{j:02d}"
    return None


def _reponses(type_: FieldType, valeur) -> tuple[list[dict], bool]:
    """Réponses FHIR d'une valeur ; le booléen dit si une conversion a échoué."""
    valeurs = valeur if isinstance(valeur, list) else [valeur]
    sortie: list[dict] = []
    echec = False
    for v in valeurs:
        if v is None or v == "":
            continue
        texte = str(v).strip()
        r: dict | None = None
        if type_ is FieldType.INT:
            try:
                n = float(texte.replace(",", "."))
                r = {"valueInteger": int(n)} if n.is_integer() and not isinstance(v, bool) else None
            except ValueError:
                r = None
        elif type_ is FieldType.NUMBER:
            try:
                r = {"valueDecimal": float(texte.replace(",", "."))}
            except ValueError:
                r = None
        elif type_ is FieldType.DATE:
            d = _date(texte)
            r = {"valueDate": d} if d else None
        elif type_ is FieldType.BOOL:
            if isinstance(v, bool):
                r = {"valueBoolean": v}
            elif texte.lower() in _VRAI | _FAUX:
                r = {"valueBoolean": texte.lower() in _VRAI}
        elif type_ is FieldType.ENUM:
            r = {"valueCoding": {"code": texte, "display": texte}}
        else:
            r = {"valueString": texte}
        if r is None:
            r, echec = {"valueString": texte}, True
        sortie.append(r)
    return sortie, echec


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
        reponses, echec = _reponses(f.type, fv.get("valeur"))
        if not reponses:
            continue
        item: dict = {"linkId": f.name, "text": f.label or f.name, "answer": reponses}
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
        # « termine » = validé à la voix par le médecin ; sinon dossier enregistré incomplet.
        "status": "completed" if result.get("statut") == "termine" else "in-progress",
        "authored": (authored or session.cree_a).isoformat(),
        "item": items,
    }
    if session.practitioner_id:
        res["author"] = {"identifier": {
            "system": f"{_base(base_url)}/fhir/practitioners", "value": session.practitioner_id,
        }}
    langue = form.langue.value if form.langue is not None else None
    if langue:
        res["language"] = langue
    return res
