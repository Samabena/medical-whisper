"""LEX-18.2 — recherche phonétique : des mots mal transcrits retrouvent le bon terme."""

from __future__ import annotations

import asyncio

import pytest

from app.application.lexicon.phonetic import (
    PhoneticIndex,
    build_proposal,
    phonetic_key,
    similarity,
)
from app.application.live.connection import Control
from app.application.live.orchestrator import RunLiveDialogue
from app.domain.entities import FieldValue, FormDefinition, FormField, FormState, LiveSession
from app.domain.value_objects import Confidence, FieldType, Language, LexiconEntry
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.stub_agent import StubSpeechAgent
from app.infrastructure.stt.lexicon import load_lexicon
from tests.fakes import InMemorySessionRepo
from tests.test_orchestrator import FakeConnection

NOMS, MED, DIAG = ("noms",), ("medicaments",), ("cim10", "pathologies")


@pytest.fixture(scope="module")
def index():
    return PhoneticIndex(load_lexicon().entries)


@pytest.mark.parametrize(("transcrit", "domaines", "attendu"), [
    ("Kwasi", NOMS, "Kouassi"),
    ("Wattara", NOMS, "Ouattara"),
    ("N'Gessan", NOMS, "N'Guessan"),
    ("Nguessan", NOMS, "N'Guessan"),
    ("Jiabaté", NOMS, "Diabaté"),
    ("Konatté", NOMS, "Konaté"),
    ("Kone", NOMS, "Koné"),
    ("amoxyciline", MED, "amoxicilline"),
    ("amoxi siline", MED, "amoxicilline"),
    ("paracetamole", MED, "paracétamol"),
    ("Coartème", MED, "Coartem"),
    ("ceftriaxonne", MED, "ceftriaxone"),
    ("métronidasol", MED, "métronidazole"),
    ("ciproflocsacine", MED, "ciprofloxacine"),
    ("doli prane", MED, "Doliprane"),
    ("drépanocitose", DIAG, "drépanocytose"),
    ("tifoïde", DIAG, "typhoïde"),
])
def test_mal_transcrit_retrouve_le_bon_terme(index, transcrit, domaines, attendu):
    m = index.suggest(transcrit, domaines)
    assert m is not None and m.term == attendu, index.search(transcrit, domaines)


@pytest.mark.parametrize("mot", ["ordinateur", "bonjour", "table", "zzz"])
def test_aucun_terme_assez_proche_repli_epellation(index, mot):
    assert index.suggest(mot, MED) is None and index.suggest(mot, NOMS) is None


def test_cle_phonetique_et_similarite():
    assert phonetic_key("Kouassi") == phonetic_key("Kwasi")
    assert phonetic_key("Ouattara") == phonetic_key("Wattara")
    assert phonetic_key("amoxicilline") == phonetic_key("amoxyciline")
    assert similarity("amoxicilline", "amoxicilline") == 1.0
    assert similarity("amoxicilline", "paracétamol") < 0.6


def test_domaines_respectes_et_ex_aequo_refuse():
    idx = PhoneticIndex([LexiconEntry("Kouassi", "noms"), LexiconEntry("amoxicilline", "medicaments")])
    assert idx.suggest("Kwasi", MED) is None  # le nom n'est pas cherché parmi les médicaments
    jumeaux = PhoneticIndex([LexiconEntry("Kasa", "noms"), LexiconEntry("Kasi", "noms")])
    assert jumeaux.suggest("Kaso", NOMS) is None  # deux candidats équivalents : on fait épeler


def test_proposition():
    assert build_proposal("amoxicilline", Language.FR) == "Vous voulez dire « amoxicilline » ?"


# --- Orchestrateur ----------------------------------------------------------------
class Extracteur:
    async def update(self, texte, form, etat: FormState, *, allow_overwrite=False):
        if "amoxyciline" in texte:
            etat.values["medicament"] = FieldValue("amoxyciline", Confidence.CONFIANT)
        if "zorglub" in texte:
            etat.values["medicament"] = FieldValue("zorglub", Confidence.CONFIANT)
        if "45 ans" in texte:
            etat.values["age"] = FieldValue(45, Confidence.CONFIANT)
        return etat


def _form():
    return FormDefinition(account_id=1, form_id="c", titre="C", fields=[
        FormField("medicament", "Médicament prescrit", FieldType.STRING, required=True),
        FormField("age", "Âge", FieldType.INT, required=True),
    ])


async def _executer(messages, index):
    session = LiveSession(account_id=1, form_id="c")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    agent = await StubSpeechAgent().open(persona="p", voice="v", language=Language.FR)
    conn = FakeConnection(messages)
    uc = RunLiveDialogue(Extracteur(), InMemorySessionResultStore(), sessions,
                         max_questions=3, max_spellings=2, lexicon=index)
    await asyncio.wait_for(uc.execute(conn, agent, _form(), session), timeout=5)
    return conn


def texte(t):
    return Control({"type": "user_text", "text": t})


async def test_proposition_acceptee_remplace_la_valeur(index):
    conn = await _executer([
        texte("il a 45 ans, amoxyciline 1 g"), texte("oui"), texte("oui c'est bon"),
    ], index)
    (q,) = [m for m in conn.sent_json if m["type"] == "agent_question"]
    assert q["kind"] == "proposition" and "amoxicilline" in q["text"]
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["form"]["medicament"] == {"valeur": "amoxicilline", "confiance": "confiant"}


async def test_proposition_refusee_puis_epellation(index):
    conn = await _executer([
        texte("il a 45 ans, amoxyciline"), texte("non"),
        texte("A, M, O, X, Y, L"), texte("oui"), texte("oui c'est bon"),
    ], index)
    assert [m["etat"] for m in conn.sent_json if m["type"] == "spelling"] == [
        "debut", "relecture", "confirme"
    ]
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["form"]["medicament"]["valeur"] == "amoxyl"


async def test_hors_lexique_sans_voisin_epellation_directe(index):
    conn = await _executer([texte("il a 45 ans, zorglub"), Control({"type": "stop"})], index)
    (q,) = [m for m in conn.sent_json if m["type"] == "agent_question"]
    assert q["kind"] == "epellation"
