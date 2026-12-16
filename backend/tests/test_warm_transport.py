"""LIVE-20.3 — connexions vers llama-server gardées ouvertes pendant les sessions."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app.infrastructure.config import Settings
from app.infrastructure.llm.factory import build_llm_client
from app.infrastructure.llm.openai_compat import OpenAICompatClient
from app.infrastructure.llm.warm_transport import WarmTransport


class Corps(httpx.AsyncByteStream):
    """Corps pas encore lu, comme celui d'une vraie connexion."""

    async def __aiter__(self):
        yield b"ok"


class FausseVoie(httpx.AsyncBaseTransport):
    toutes: list["FausseVoie"] = []

    def __init__(self, max_connections: int = 1) -> None:
        self.secours = max_connections > 1
        self.recues: list[str] = []
        self.delai = 0.0
        self.erreur: Exception | None = None
        FausseVoie.toutes.append(self)

    async def handle_async_request(self, request):
        self.recues.append(request.url.path)
        await asyncio.sleep(self.delai)
        if self.erreur is not None:
            raise self.erreur
        return httpx.Response(200, stream=Corps())


@pytest.fixture
def voies():
    FausseVoie.toutes = []
    return FausseVoie.toutes


def _client(ping_after_s=0.05):
    t = WarmTransport(factory=FausseVoie, ping_after_s=ping_after_s)
    return t, httpx.AsyncClient(transport=t, base_url="http://gpu")


def _ping():
    return httpx.Request("GET", "http://gpu/ping")


async def test_requetes_successives_reprennent_la_meme_voie(voies):
    _, http = _client()
    for _ in range(3):
        await http.get("/a")
    assert [len(v.recues) for v in voies] == [3, 0, 0, 0]


async def test_requetes_paralleles_puis_secours(voies):
    _, http = _client()
    for v in voies:
        v.delai = 0.02
    await asyncio.gather(*(http.get("/a") for _ in range(5)))
    assert [len(v.recues) for v in voies] == [1, 1, 1, 2] and voies[3].secours


async def test_entretien_de_toutes_les_voies_une_a_la_fois_puis_arret(voies):
    t, _ = _client()
    en_cours, maximum = 0, 0
    d_origine = FausseVoie.handle_async_request

    async def compte(self, request):
        nonlocal en_cours, maximum
        en_cours += 1
        maximum = max(maximum, en_cours)
        await asyncio.sleep(0.005)
        en_cours -= 1
        return await d_origine(self, request)

    for v in voies:
        v.handle_async_request = compte.__get__(v)
    un, deux = t.hold(_ping), t.hold(_ping)  # deux sessions
    await asyncio.sleep(0.5)
    assert all(len(v.recues) >= 2 for v in voies[:3]) and not voies[3].recues
    assert maximum == 1
    un()
    un()  # rendre deux fois ne compte qu'une fois
    avant = sum(len(v.recues) for v in voies)
    await asyncio.sleep(0.3)
    assert sum(len(v.recues) for v in voies) > avant  # l'autre session continue
    deux()
    await asyncio.sleep(0)
    avant = sum(len(v.recues) for v in voies)
    await asyncio.sleep(0.3)
    assert sum(len(v.recues) for v in voies) == avant


async def test_voie_liberee_apres_erreur_annulation_ou_abandon(voies):
    t, http = _client()
    voies[0].erreur = httpx.RemoteProtocolError("ferme")
    with pytest.raises(httpx.RemoteProtocolError):
        await http.get("/a")
    voies[0].erreur, voies[0].delai = None, 10
    tache = asyncio.create_task(http.get("/a"))
    await asyncio.sleep(0.01)
    tache.cancel()
    await asyncio.gather(tache, return_exceptions=True)
    voies[0].delai = 0
    async with http.stream("GET", "/a"):
        pass  # réponse jamais lue (l'utilisateur a coupé l'agent)
    assert all(not lane.busy and lane.last == 0 for lane in t._lanes)


async def test_entretien_survit_a_une_panne(voies):
    t, _ = _client()
    for v in voies:
        v.erreur = httpx.ConnectError("GPU éteint")
    fin = t.hold(_ping)
    await asyncio.sleep(0.05)
    assert t._task is not None and not t._task.done()
    fin()


async def test_vrai_serveur_connexions_reutilisees():
    """Contre un vrai serveur HTTP : après l'entretien, aucune requête n'ouvre de connexion."""
    ouvertes = 0

    async def servir(lecteur, ecrivain):
        nonlocal ouvertes
        ouvertes += 1
        try:
            while await lecteur.readuntil(b"\r\n\r\n"):
                corps = b'{"data": [{"id": "m"}]}'
                ecrivain.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(corps), corps))
                await ecrivain.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            ecrivain.close()

    serveur = await asyncio.start_server(servir, "127.0.0.1", 0)
    client = OpenAICompatClient(f"http://127.0.0.1:{serveur.sockets[0].getsockname()[1]}/v1")
    fin = client.keep_warm()
    try:
        await asyncio.sleep(0.5)
        assert ouvertes == 3
        await asyncio.gather(client.list_models(), client.list_models())
        assert await client.list_models() == ["m"] and ouvertes == 3
    finally:
        fin()
        await client.aclose()
        serveur.close()


def test_un_seul_client_pour_tous_les_usages():
    s = Settings(llm_url="http://gpu-partage/v1")
    assert build_llm_client(s) is build_llm_client(s)
    assert build_llm_client(s) is not build_llm_client(Settings(llm_url="http://autre/v1"))
