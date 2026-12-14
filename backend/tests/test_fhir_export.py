"""API-24.5 — Export FHIR R4 : Questionnaire et QuestionnaireResponse."""

from __future__ import annotations

import asyncio
from datetime import datetime

from app.application.export.fhir import ORIGINAL_TEXT, questionnaire, questionnaire_response, structure_definitions
from app.domain.entities import FormDefinition, FormField, LiveSession
from app.domain.value_objects import FieldType, FormStatus, Language
from tests.test_integration_api import _client, _seed

BASE = "https://djeli.example"


def _form() -> FormDefinition:
    return FormDefinition(
        account_id=1, form_id="consultation_v1", titre="Consultation", version=3, langue=Language.FR,
        fields=[
            FormField("nom", "Nom", FieldType.STRING, required=True),
            FormField("naissance", "Date de naissance", FieldType.DATE),
            FormField("age", "Âge", FieldType.INT),
            FormField("temperature", "Température", FieldType.NUMBER),
            FormField("sexe", "Sexe", FieldType.ENUM, enum_values=["F", "M"]),
            FormField("enceinte", "Enceinte", FieldType.BOOL),
            FormField("symptomes", "Symptômes", FieldType.TEXT),
            FormField("tension", "Tension", FieldType.STRING),
        ],
    )


def test_questionnaire():
    q = questionnaire(_form(), BASE)
    assert q["resourceType"] == "Questionnaire" and q["status"] == "active"
    assert q["url"] == f"{BASE}/fhir/Questionnaire/consultation_v1" and q["version"] == "3"
    types = {i["linkId"]: i["type"] for i in q["item"]}
    assert types == {"nom": "string", "naissance": "date", "age": "integer", "temperature": "decimal",
                     "sexe": "open-choice", "enceinte": "boolean", "symptomes": "text", "tension": "string"}
    sexe = next(i for i in q["item"] if i["linkId"] == "sexe")
    assert [o["valueCoding"]["code"] for o in sexe["answerOption"]] == ["F", "M"]
    assert next(i for i in q["item"] if i["linkId"] == "nom")["required"] is True


def test_questionnaire_response_types_confiance_et_manquants():
    session = LiveSession(account_id=1, form_id="consultation_v1", practitioner_id="med-7f3a")
    result = {"statut": "termine", "formulaire": {
        "nom": {"valeur": "Kouassi", "confiance": "confiant"},
        "naissance": {"valeur": "03/05/1982", "confiance": "confiant"},
        "age": {"valeur": "42", "confiance": "incertain"},
        "temperature": {"valeur": "38,5", "confiance": "confiant"},
        "sexe": {"valeur": "F", "confiance": "confiant"},
        "enceinte": {"valeur": "non", "confiance": "confiant"},
        "symptomes": {"valeur": ["toux", "fièvre"], "confiance": "confiant"},
        "tension": {"valeur": None, "confiance": "manquant"},
    }}
    qr = questionnaire_response(_form(), session, result, BASE)
    assert qr["resourceType"] == "QuestionnaireResponse" and qr["status"] == "completed"
    assert qr["questionnaire"] == f"{BASE}/fhir/Questionnaire/consultation_v1|3"
    assert qr["author"]["identifier"]["value"] == "med-7f3a"
    rep = {i["linkId"]: i for i in qr["item"]}
    assert "tension" not in rep  # manquant : pas de réponse
    assert rep["naissance"]["answer"] == [{"valueDate": "1982-05-03"}]
    assert rep["age"]["answer"] == [{"valueInteger": 42}]
    assert rep["age"]["extension"][0]["valueCode"] == "incertain"
    assert rep["temperature"]["answer"] == [{"valueDecimal": 38.5}]
    assert rep["sexe"]["answer"] == [{"valueCoding": {"code": "F", "display": "F"}}]
    assert rep["enceinte"]["answer"] == [{"valueBoolean": False}]
    assert rep["symptomes"]["answer"] == [{"valueString": "toux, fièvre"}]  # une seule réponse par item
    assert [i["linkId"] for i in qr["item"]] == ["nom", "naissance", "age", "temperature", "sexe",
                                               "enceinte", "symptomes"]  # ordre du formulaire


def test_valeur_non_convertible_gardee_en_texte():
    session = LiveSession(account_id=1, form_id="consultation_v1")
    result = {"statut": "incomplet", "formulaire": {
        "naissance": {"valeur": "début mai 1982", "confiance": "confiant"},
        "age": {"valeur": "quarante-deux", "confiance": "confiant"},
    }}
    qr = questionnaire_response(_form(), session, result, BASE)
    assert qr["status"] == "in-progress" and "author" not in qr
    rep = {i["linkId"]: i for i in qr["item"]}
    assert rep["naissance"]["answer"] == [
        {"extension": [{"url": ORIGINAL_TEXT, "valueString": "début mai 1982"}]}]
    assert rep["age"]["extension"][0]["url"].endswith("valeur-non-convertie")


def _reponse_de(champ: str, valeur) -> dict:
    session = LiveSession(account_id=1, form_id="consultation_v1")
    result = {"statut": "termine", "formulaire": {champ: {"valeur": valeur, "confiance": "confiant"}}}
    return questionnaire_response(_form(), session, result, BASE)["item"][0]


def test_regles_du_validateur_hl7():
    """Défauts trouvés par le validateur officiel HL7 (validator_cli 7.0.10, FHIR 4.0.1)."""
    q = questionnaire(_form(), BASE)
    assert q["id"] == "consultation-v1" and q["name"] == "Consultation_v1"  # pas de « _ » dans un id
    form = _form()
    form.form_id = "2 visites"
    q = questionnaire(form, BASE)
    assert q["id"] == "2-visites" and q["name"] == "Q_2_visites" and q["url"].endswith("/2%20visites")

    assert "valueDate" not in _reponse_de("naissance", "31/02/1982")["answer"][0]  # date inexistante
    assert "valueDate" not in _reponse_de("naissance", "1982-13-01")["answer"][0]
    assert "valueDecimal" not in _reponse_de("temperature", "nan")["answer"][0]
    assert _reponse_de("sexe", "f")["answer"] == [{"valueCoding": {"code": "F", "display": "F"}}]
    hors_liste = _reponse_de("sexe", "femme")
    assert hors_liste["answer"] == [{"valueString": "femme"}] and "extension" in hors_liste

    session = LiveSession(account_id=1, form_id="consultation_v1")
    vide = questionnaire_response(_form(), session, {"statut": "incomplet", "formulaire": {}}, BASE,
                                  authored=datetime(2026, 12, 14, 10, 0))
    assert "item" not in vide and vide["authored"] == "2026-12-14T10:00:00+00:00"


def test_definitions_des_extensions_publiees():
    s = _seed()
    r = _client(s).get("/v1/fhir/structure-definitions", headers={"X-API-Key": s.cle})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/fhir+json")
    urls = [e["resource"]["url"] for e in r.json()["entry"]]
    assert urls == [d["url"] for d in structure_definitions("http://testserver")]


def test_api_resultat_et_formulaire_en_fhir():
    s = _seed()
    client = _client(s)
    auth = {"X-API-Key": s.cle}
    sid = client.post("/v1/integration/sessions", json={"form_id": "consult"}, headers=auth).json()["session_id"]
    asyncio.run(s.results.save(sid, {"statut": "termine",
                                     "formulaire": {"nom": {"valeur": "Martin", "confiance": "confiant"}}}))

    json_ = client.get(f"/v1/integration/sessions/{sid}/result", headers=auth)
    assert json_.json()["formulaire"]["nom"]["valeur"] == "Martin"  # défaut inchangé

    fhir = client.get(f"/v1/integration/sessions/{sid}/result?format=fhir", headers=auth)
    assert fhir.status_code == 200 and fhir.headers["content-type"].startswith("application/fhir+json")
    corps = fhir.json()
    assert corps["resourceType"] == "QuestionnaireResponse" and corps["id"] == sid
    assert corps["item"][0]["answer"] == [{"valueString": "Martin"}]
    assert corps["questionnaire"].startswith("http://testserver/fhir/Questionnaire/consult|")

    par_accept = client.get(f"/v1/integration/sessions/{sid}/result",
                            headers={**auth, "Accept": "application/fhir+json"})
    assert par_accept.json()["resourceType"] == "QuestionnaireResponse"

    form = asyncio.run(s.forms.get(s.account.id, "consult"))
    form.statut = FormStatus.PUBLISHED  # la définition n'est servie qu'une fois publiée
    q = client.get("/v1/integration/forms/consult?format=fhir", headers=auth).json()
    assert q["resourceType"] == "Questionnaire" and q["item"][0]["linkId"] == "nom"
    assert client.get("/v1/integration/forms/consult?format=xml", headers=auth).status_code == 422
