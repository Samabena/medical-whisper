"""VOX-12.3 — agent `OpenAICompatStreamingReply` (llama-server) : flux, historique, erreurs."""

from __future__ import annotations

import json

import httpx
import pytest

from app.application.ports.llm import LlmUnavailableError
from app.domain.value_objects import Language
from app.infrastructure.config import Settings
from app.infrastructure.llm.openai_compat import OpenAICompatClient
from app.infrastructure.speech.factory import build_speech_agent
from app.infrastructure.speech.reply import OpenAICompatStreamingReply
from app.infrastructure.speech.sandwich import SandwichSpeechAgent


def sse(*morceaux: str) -> bytes:
    corps = "".join(
        "data: " + json.dumps({"choices": [{"delta": {"content": m}}]}) + "\n\n" for m in morceaux
    )
    return (corps + "data: [DONE]\n\n").encode()


class FauxGpu:
    """Serveur llama-server simulé : rejoue des réponses et garde les requêtes reçues."""

    def __init__(self, *reponses: tuple[str, ...]) -> None:
        self.reponses = list(reponses)
        self.requetes: list[dict] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requetes.append(json.loads(req.content))
        return httpx.Response(200, content=sse(*self.reponses.pop(0)))


def reply_avec(gpu) -> OpenAICompatStreamingReply:
    client = OpenAICompatClient("http://gpu/v1", transport=httpx.MockTransport(gpu))
    return OpenAICompatStreamingReply(
        client=client, persona="Assistant de consultation.", language=Language.FR, max_tokens=50
    )


async def test_ouverture_puis_reponse_en_flux_avec_historique():
    gpu = FauxGpu(("Bonjour, ", "je vous écoute."), ("Quel âge ", "a-t-il ?"))
    reply = reply_avec(gpu)

    ouverture = [m async for m in reply.opening()]
    assert "".join(ouverture) == "Bonjour, je vous écoute."

    reponse = [m async for m in reply.reply("Le patient s'appelle Kouassi.")]
    assert "".join(reponse) == "Quel âge a-t-il ?"

    second = gpu.requetes[1]["messages"]
    assert second[0]["role"] == "system"  # persona
    assert second[-1] == {"role": "user", "content": "Le patient s'appelle Kouassi."}
    # L'amorce interne d'ouverture est retirée ; la réplique d'ouverture reste.
    assert {"role": "assistant", "content": "Bonjour, je vous écoute."} in second
    assert sum(1 for m in second if m["role"] == "user") == 1
    assert gpu.requetes[1]["max_tokens"] == 50


async def test_contexte_glissant_remplace_sans_empiler():
    gpu = FauxGpu(("ok",), ("ok",))
    reply = reply_avec(gpu)
    reply.set_context("Nom : manquant")
    _ = [m async for m in reply.reply("a")]
    reply.set_context("Nom : Kouassi")
    _ = [m async for m in reply.reply("b")]
    systemes = [m["content"] for m in gpu.requetes[1]["messages"] if m["role"] == "system"]
    assert systemes[1:] == ["Nom : Kouassi"]


async def test_panne_gpu_remonte_en_llm_unavailable():
    def panne(req):
        raise httpx.ConnectError("refused", request=req)

    reply = reply_avec(panne)
    with pytest.raises(LlmUnavailableError):
        async for _ in reply.reply("bonjour"):
            pass


async def test_requete_refusee_rend_un_tour_muet_sans_exception():
    reply = reply_avec(lambda req: httpx.Response(400, text="context too long"))
    assert [m async for m in reply.reply("bonjour")] == []
    # Aucun message assistant vide ajouté à l'historique.
    assert not any(m["role"] == "assistant" for m in reply._messages)


async def test_abandon_du_flux_au_barge_in():
    reply = reply_avec(FauxGpu(("a", "b", "c")))
    gen = reply.reply("x")
    assert await gen.__anext__() == "a"
    await gen.aclose()


# --- VOX-14.4 : audio de la phrase joint ----------------------------------------
async def test_audio_joint_au_message_utilisateur_puis_retire_de_l_historique():
    import base64

    gpu = FauxGpu(("Quel âge ?",), ("Noté.",))
    reply = reply_avec(gpu)
    reply.attach_audio = True
    pcm = b"\x01\x00" * 1600  # 0,1 s à 16 kHz

    _ = [m async for m in reply.reply("Le patient s'appelle Kouassi.", audio=pcm)]
    contenu = gpu.requetes[0]["messages"][-1]["content"]
    assert contenu[0] == {"type": "text", "text": "Le patient s'appelle Kouassi."}
    assert contenu[1]["type"] == "input_audio"
    assert contenu[1]["input_audio"]["format"] == "wav"
    wav = base64.b64decode(contenu[1]["input_audio"]["data"])
    assert wav[:4] == b"RIFF" and wav.endswith(pcm)

    # Tour suivant : l'historique ne renvoie que le texte du tour précédent.
    _ = [m async for m in reply.reply("Il a 45 ans.", audio=pcm)]
    second = gpu.requetes[1]["messages"]
    assert {"role": "user", "content": "Le patient s'appelle Kouassi."} in second
    assert sum(1 for m in second if isinstance(m["content"], list)) == 1  # le tour courant


async def test_sans_option_l_audio_est_ignore():
    gpu = FauxGpu(("ok",))
    reply = reply_avec(gpu)
    _ = [m async for m in reply.reply("bonjour", audio=b"\x00\x00" * 100)]
    assert gpu.requetes[0]["messages"][-1] == {"role": "user", "content": "bonjour"}


async def test_audio_retire_de_l_historique_meme_si_le_gpu_tombe():
    def panne(req):
        raise httpx.ConnectError("refused", request=req)

    reply = reply_avec(panne)
    reply.attach_audio = True
    with pytest.raises(LlmUnavailableError):
        async for _ in reply.reply("bonjour", audio=b"\x00\x00" * 100):
            pass
    assert all(isinstance(m["content"], str) for m in reply._messages)


def test_factory_branche_openai_compat_avec_client_partage():
    s = Settings(
        _env_file=None, jwt_secret="x" * 32, admin_password="y",
        speech_agent="sandwich", agent_backend="openai_compat",
        llm_url="http://gpu:8080/v1", llm_api_key="k", llm_agent_model="agent-model",
    )
    agent = build_speech_agent(s)
    assert isinstance(agent, SandwichSpeechAgent)
    r1 = agent.reply_factory("p", Language.FR)
    r2 = agent.reply_factory("p", Language.FR)
    assert isinstance(r1, OpenAICompatStreamingReply)
    assert r1.client is r2.client  # une seule pile de connexions vers le GPU
    assert r1.client.base_url == "http://gpu:8080/v1"
    assert r1.model == "agent-model"
