"""EXTR-12.4 — extracteur `OpenAICompatFlatExtractor` (llama-server, JSON imposé)."""

from __future__ import annotations

import json

import httpx

from app.application.forms.extractor import FormExtractor
from app.domain.entities import FormDefinition, FormField, FormState
from app.domain.value_objects import Confidence, FieldType
from app.infrastructure.config import Settings
from app.infrastructure.extraction.factory import build_flat_extractor
from app.infrastructure.extraction.openai_flat_extractor import (
    OpenAICompatFlatExtractor,
    build_response_format,
)
from app.infrastructure.llm.openai_compat import OpenAICompatClient


def _form() -> FormDefinition:
    return FormDefinition(
        account_id=1,
        form_id="consultation",
        titre="Consultation",
        fields=[
            FormField("nom", "Nom", FieldType.STRING, required=True),
            FormField("age", "Âge", FieldType.INT),
        ],
    )


def extracteur(handler) -> OpenAICompatFlatExtractor:
    client = OpenAICompatClient("http://gpu/v1", transport=httpx.MockTransport(handler))
    return OpenAICompatFlatExtractor(client)


def repond(contenu: str, vu: dict | None = None):
    def handler(req: httpx.Request) -> httpx.Response:
        if vu is not None:
            vu["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": contenu}}]})

    return handler


async def test_json_valide_extrait_et_nulls_ignores():
    vu: dict = {}
    ex = extracteur(repond('{"nom": "Kouassi", "age": null}', vu))
    assert await ex.extract("Le patient s'appelle Kouassi.", _form()) == {"nom": "Kouassi"}
    corps = vu["body"]
    assert corps["temperature"] == 0.0
    assert corps["response_format"]["type"] == "json_schema"
    assert corps["messages"][0]["role"] == "system"
    assert corps["messages"][1]["content"] == "Le patient s'appelle Kouassi."


def test_response_format_impose_tous_les_champs_nullables():
    fmt = build_response_format(_form())
    schema = fmt["json_schema"]["schema"]
    assert schema["required"] == ["nom", "age"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["age"]["type"] == ["integer", "null"]


async def test_json_invalide_ignore_sans_crash():
    ex = extracteur(repond("désolé, je ne peux pas"))
    assert await ex.extract("Kouassi", _form()) == {}


async def test_champ_hors_formulaire_ignore():
    ex = extracteur(repond('{"nom": "Kouassi", "inconnu": "x"}'))
    assert await ex.extract("Kouassi", _form()) == {"nom": "Kouassi"}


async def test_gpu_en_panne_rend_vide_sans_crash():
    def panne(req):
        raise httpx.ConnectError("refused", request=req)

    assert await extracteur(panne).extract("Kouassi", _form()) == {}


async def test_transcript_vide_sans_appel():
    def interdit(req):
        raise AssertionError("aucun appel attendu")

    assert await extracteur(interdit).extract("   ", _form()) == {}


async def test_fusion_preservee_via_form_extractor():
    """Un champ confiant n'est pas écrasé par une extraction ultérieure (FormExtractor)."""
    reponses = iter(['{"nom": "Kouassi", "age": null}', '{"nom": "Konan", "age": 45}'])

    def handler(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": next(reponses)}}]})

    fe = FormExtractor(extracteur(handler))
    st = await fe.update("Kouassi", _form(), FormState())
    st = await fe.update("Konan 45 ans", _form(), st)
    assert st.values["nom"].valeur == "Kouassi"
    assert st.values["age"].valeur == 45
    assert st.values["age"].confiance is Confidence.CONFIANT


def test_factory_openai_compat():
    s = Settings(
        _env_file=None, jwt_secret="x" * 32, admin_password="y",
        extractor_backend="openai_compat", llm_url="http://gpu:8080/v1",
    )
    assert isinstance(build_flat_extractor(s), OpenAICompatFlatExtractor)
