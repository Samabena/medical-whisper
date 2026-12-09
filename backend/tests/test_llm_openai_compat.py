"""INF-12.2 — client OpenAI compatible (llama-server) : flux SSE, JSON, erreurs."""

from __future__ import annotations

import json

import httpx
import pytest

from app.application.ports.llm import LlmError, LlmUnavailableError
from app.infrastructure.config import Settings
from app.infrastructure.llm.openai_compat import OpenAICompatClient


def sse(*morceaux: str) -> bytes:
    lignes = [
        "data: " + json.dumps({"choices": [{"delta": {"content": m}}]}) + "\n\n" for m in morceaux
    ]
    lignes.insert(0, ": keep-alive\n\n")
    lignes.append("data: [DONE]\n\n")
    return "".join(lignes).encode()


def client_pour(handler) -> OpenAICompatClient:
    return OpenAICompatClient(
        "http://gpu:8080/v1/", api_key="k", transport=httpx.MockTransport(handler)
    )


async def test_stream_chat_assemble_les_morceaux_et_envoie_la_cle():
    vu: dict = {}

    def handler(req: httpx.Request) -> httpx.Response:
        vu["auth"] = req.headers.get("authorization")
        vu["url"] = str(req.url)
        vu["body"] = json.loads(req.content)
        return httpx.Response(200, content=sse("Bon", "jour", "."))

    client = client_pour(handler)
    morceaux = [m async for m in client.stream_chat([{"role": "user", "content": "x"}], max_tokens=7)]
    assert morceaux == ["Bon", "jour", "."]
    assert vu["auth"] == "Bearer k"
    assert vu["url"] == "http://gpu:8080/v1/chat/completions"
    assert vu["body"]["stream"] is True and vu["body"]["max_tokens"] == 7
    assert vu["body"]["model"] == "qwen3-omni"


async def test_stream_chat_ferme_proprement_si_on_arrete_de_lire():
    client = client_pour(lambda req: httpx.Response(200, content=sse("a", "b", "c")))
    gen = client.stream_chat([{"role": "user", "content": "x"}])
    assert await gen.__anext__() == "a"
    await gen.aclose()  # barge-in : abandon du flux sans exception


@pytest.mark.parametrize("code", [500, 503, 401, 403])
async def test_erreurs_serveur_ou_cle_refusee_sont_une_indisponibilite(code):
    client = client_pour(lambda req: httpx.Response(code, text="ko"))
    with pytest.raises(LlmUnavailableError):
        async for _ in client.stream_chat([{"role": "user", "content": "x"}]):
            pass
    with pytest.raises(LlmUnavailableError):
        await client.chat([{"role": "user", "content": "x"}])


async def test_400_est_une_erreur_simple_pas_une_panne():
    client = client_pour(lambda req: httpx.Response(400, text="context too long"))
    with pytest.raises(LlmError) as exc:
        await client.chat([{"role": "user", "content": "x"}])
    assert not isinstance(exc.value, LlmUnavailableError)


async def test_connexion_impossible_est_une_indisponibilite():
    def handler(req):
        raise httpx.ConnectError("refused", request=req)

    client = client_pour(handler)
    with pytest.raises(LlmUnavailableError):
        await client.chat([{"role": "user", "content": "x"}])
    with pytest.raises(LlmUnavailableError):
        async for _ in client.stream_chat([{"role": "user", "content": "x"}]):
            pass


async def test_delai_depasse_est_une_indisponibilite():
    def handler(req):
        raise httpx.ReadTimeout("lent", request=req)

    with pytest.raises(LlmUnavailableError):
        await client_pour(handler).chat([{"role": "user", "content": "x"}])


async def test_chat_transmet_response_format_et_rend_le_texte():
    vu: dict = {}

    def handler(req):
        vu["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"a": 1}'}}]})

    fmt = {"type": "json_schema", "json_schema": {"name": "f", "schema": {"type": "object"}}}
    texte = await client_pour(handler).chat([{"role": "user", "content": "x"}], response_format=fmt)
    assert texte == '{"a": 1}'
    assert vu["body"]["response_format"] == fmt and vu["body"]["temperature"] == 0.0


async def test_reponse_illisible():
    client = client_pour(lambda req: httpx.Response(200, json={"oops": True}))
    with pytest.raises(LlmError):
        await client.chat([{"role": "user", "content": "x"}])


async def test_list_models():
    client = client_pour(
        lambda req: httpx.Response(200, json={"data": [{"id": "qwen3-omni"}]})
    )
    assert await client.list_models() == ["qwen3-omni"]


def test_config_llm_par_defaut_local_et_sans_cle():
    s = Settings(_env_file=None, jwt_secret="x" * 32, admin_password="y")
    assert s.llm_url.startswith("http://127.0.0.1")
    assert s.llm_api_key == ""
    assert s.llm_model == "qwen3-omni"
