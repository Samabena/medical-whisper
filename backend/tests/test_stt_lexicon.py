"""Lexique global de hotwords STT : chargement, fusion priorisée, cap, handshake."""

from __future__ import annotations

import asyncio
import json

from app.domain.value_objects import Language
from app.infrastructure.stt.lexicon import Lexicon, load_lexicon, merge_hotwords
from app.infrastructure.stt.whisperlive import WhisperLiveStream


def _lexicon() -> Lexicon:
    return Lexicon(
        prenoms=("Kouassi", "Kouadio", "Aya"),
        noms_famille=("Koné", "Traoré"),
        pathologies=("paludisme", "drépanocytose"),
        medicaments=("artésunate",),
    )


def test_merge_priorise_le_formulaire_puis_les_categories():
    mots = merge_hotwords(["tension", "diagnostic"], _lexicon(), max_words=100)
    # Le vocabulaire du formulaire ouvre la liste (la tête survit à la troncature Whisper).
    assert mots[:2] == ["tension", "diagnostic"]
    # Toutes les catégories sont représentées (budget suffisant).
    for terme in ("Kouassi", "Koné", "paludisme", "artésunate"):
        assert terme in mots


def test_merge_respecte_le_cap():
    mots = merge_hotwords(["a", "b"], _lexicon(), max_words=4)
    assert len(mots) == 4
    assert mots[:2] == ["a", "b"]  # le formulaire n'est jamais évincé


def test_merge_dedoublonne_insensible_a_la_casse():
    mots = merge_hotwords(["kouassi", "Palu"], _lexicon(), max_words=100)
    assert mots.count("kouassi") == 1
    assert "Kouassi" not in mots  # déjà couvert par le hotword du formulaire


def test_merge_redistribue_le_budget_des_categories_vides():
    # Seuls des prénoms : le budget des catégories vides leur est redistribué.
    lex = Lexicon(prenoms=tuple(f"P{i}" for i in range(50)))
    mots = merge_hotwords([], lex, max_words=20)
    assert len(mots) == 20  # budget entièrement consommé
    assert mots[0] == "P0"  # tête de fichier = priorité


def test_load_lexicon_charge_les_fichiers_du_package():
    lex = load_lexicon()
    # Les 4 fichiers versionnés sont présents et non vides.
    assert lex.prenoms and lex.noms_famille and lex.pathologies and lex.medicaments
    assert "Kouassi" in lex.prenoms
    assert any("palu" in p.casefold() for p in lex.pathologies)


def test_load_lexicon_dossier_absent_ne_bloque_pas(tmp_path):
    load_lexicon.cache_clear()
    lex = load_lexicon(str(tmp_path / "inexistant"))
    assert lex == Lexicon()
    load_lexicon.cache_clear()


class _FakeWs:
    """Faux WebSocket : enregistre le handshake, flux de lecture vide."""

    def __init__(self) -> None:
        self.sent: list = []
        self._closed = asyncio.Event()

    async def send(self, data) -> None:
        self.sent.append(data)

    def __aiter__(self):
        return self

    async def __anext__(self):
        await self._closed.wait()
        raise StopAsyncIteration

    async def close(self) -> None:
        self._closed.set()


async def test_handshake_fusionne_lexique_et_initial_prompt(monkeypatch):
    import websockets

    fake = _FakeWs()

    async def fake_connect(url, max_size=None):
        return fake

    monkeypatch.setattr(websockets, "connect", fake_connect)

    stream = WhisperLiveStream(
        url="ws://test",
        lexicon=_lexicon(),
        max_hotwords=6,
        initial_prompt="Consultation médicale en Côte d'Ivoire.",
    )
    session = await stream.open(language=Language.FR, hotwords=["tension"])
    try:
        config = json.loads(fake.sent[0])
        hotwords = config["hotwords"].split(" ")
        assert hotwords[0] == "tension"  # formulaire en tête
        assert len(hotwords) <= 6  # cap respecté
        assert any(h in {"Kouassi", "Kouadio", "Aya"} for h in hotwords)  # lexique fusionné
        assert config["initial_prompt"] == "Consultation médicale en Côte d'Ivoire."
    finally:
        await session.close()


async def test_handshake_sans_lexique_reste_inchange(monkeypatch):
    import websockets

    fake = _FakeWs()

    async def fake_connect(url, max_size=None):
        return fake

    monkeypatch.setattr(websockets, "connect", fake_connect)

    stream = WhisperLiveStream(url="ws://test")  # ni lexique, ni initial_prompt
    session = await stream.open(language=Language.FR, hotwords=["dyspnée"])
    try:
        config = json.loads(fake.sent[0])
        assert config["hotwords"] == "dyspnée"
        assert "initial_prompt" not in config
    finally:
        await session.close()
