"""EXTR-15.3 — correcteur final via llama-server : requête, parsing, câblage."""

from __future__ import annotations

import json

import httpx
import pytest

from app.application.live.correction import apply_corrections
from app.domain.entities import FieldCorrection, FieldValue, FormDefinition, FormField, FormState
from app.domain.value_objects import Confidence, FieldType
from app.infrastructure.config import Settings
from app.infrastructure.extraction.factory import build_corrector
from app.infrastructure.extraction.openai_corrector import OpenAICompatCorrector, parse_corrections
from app.infrastructure.llm.openai_compat import OpenAICompatClient


def _form() -> FormDefinition:
    return FormDefinition(account_id=1, form_id="c", titre="C", fields=[
        FormField("nom", "Nom", FieldType.STRING, required=True),
        FormField("dose", "Dose", FieldType.STRING),
    ])


def correcteur(contenu: str, vu: dict | None = None) -> OpenAICompatCorrector:
    def handler(req: httpx.Request) -> httpx.Response:
        if vu is not None:
            vu["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": contenu}}]})

    return OpenAICompatCorrector(OpenAICompatClient("http://gpu/v1", transport=httpx.MockTransport(handler)))


async def test_requete_contient_dictee_etat_et_schema():
    vu: dict = {}
    reponse = json.dumps({"corrections": [{"champ": "dose", "ancienne": "50 mg", "nouvelle": "500 mg",
                                           "type": "contradiction", "raison": "tour 4"}]})
    state = FormState(values={"dose": FieldValue("50 mg", Confidence.CONFIANT)})
    dictee = "[tour 1] Médecin : 50 mg\n[tour 4] Médecin : pardon, 500 mg"
    corrections = await correcteur(reponse, vu).propose(dictee, _form(), state)
    assert corrections == [FieldCorrection("dose", "50 mg", "500 mg", "tour 4", "contradiction")]
    corps = vu["body"]
    assert corps["temperature"] == 0.0
    schema = corps["response_format"]["json_schema"]["schema"]
    assert schema["properties"]["corrections"]["items"]["properties"]["champ"]["enum"] == ["nom", "dose"]
    message = corps["messages"][1]["content"]
    assert "pardon, 500 mg" in message and '"dose": {"valeur": "50 mg"' in message
    # Bout en bout avec les règles : la correction est retenue.
    nouveau, retenues = apply_corrections(_form(), state, corrections, dictee)
    assert nouveau.values["dose"].valeur == "500 mg" and retenues


def test_parsing_ignore_les_entrees_mal_formees():
    contenu = json.dumps({"corrections": [
        {"champ": "nom", "ancienne": None, "nouvelle": "Kouassi", "type": "bizarre", "raison": ""},
        {"champ": "", "nouvelle": "x"},
        {"champ": "dose"},
        "pas un objet",
    ]})
    assert parse_corrections(contenu) == [FieldCorrection("nom", None, "Kouassi", "", "contradiction")]


async def test_reponse_illisible_rend_liste_vide():
    assert await correcteur("rien à corriger").propose("[tour 1] x", _form(), FormState()) == []


async def test_dictee_vide_sans_appel():
    def interdit(req):
        raise AssertionError

    c = OpenAICompatCorrector(OpenAICompatClient("http://gpu/v1", transport=httpx.MockTransport(interdit)))
    assert await c.propose("  ", _form(), FormState()) == []


@pytest.mark.parametrize("backend,attendu", [("none", type(None)), ("openai_compat", OpenAICompatCorrector)])
def test_factory(backend, attendu):
    s = Settings(_env_file=None, jwt_secret="x" * 32, admin_password="y", corrector_backend=backend)
    assert isinstance(build_corrector(s), attendu)
