"""LIVE-17.3 — sous-état épellation : scénario confirmé, scénario refusé deux fois, déclencheurs."""

from __future__ import annotations

import asyncio

from app.application.live.connection import Control
from app.application.live.orchestrator import RunLiveDialogue
from app.application.live.spelling_mode import (
    SpellingState,
    format_spelled,
    is_spellable,
    spelling_step,
    strip_spell_trigger,
    target_field,
    wants_to_spell,
)
from app.domain.entities import FieldValue, FormDefinition, FormField, FormState, LiveSession
from app.domain.value_objects import Confidence, FieldType, Language
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.stub_agent import StubSpeechAgent
from tests.fakes import InMemorySessionRepo
from tests.test_orchestrator import FakeConnection

FR = Language.FR


def _form():
    return FormDefinition(account_id=1, form_id="c", titre="C", fields=[
        FormField("nom", "Nom du patient", FieldType.STRING, required=True),
        FormField("age", "Âge", FieldType.INT, required=True),
        FormField("traitement", "Traitement", FieldType.STRING),
        FormField("motif", "Motif", FieldType.TEXT),
    ])


# --- Logique pure -----------------------------------------------------------------
def test_champs_epelables():
    f = {c.name: c for c in _form().fields}
    assert is_spellable(f["nom"]) and is_spellable(f["traitement"])
    assert not is_spellable(f["age"]) and not is_spellable(f["motif"])


def test_declencheur_et_lettres_dans_la_foulee():
    assert wants_to_spell("Je vais épeler le nom", FR)
    assert wants_to_spell("attendez, je vous l'épelle", FR)
    assert not wants_to_spell("Le patient s'appelle Kouassi", FR)
    assert strip_spell_trigger("je vais épeler le nom : K, O, N, E", FR) == "K, O, N, E"
    assert strip_spell_trigger("Je vais épeler K O N E", FR) == "K O N E"


def test_champ_vise():
    form, etat = _form(), FormState()
    assert target_field(form, etat, "je vais épeler le traitement") == "traitement"
    assert target_field(form, etat, "je vais épeler") == "nom"  # premier épelable manquant
    etat.values["traitement"] = FieldValue("amoxi", Confidence.INCERTAIN, source_turn=3)
    assert target_field(form, etat, "je vais épeler") == "traitement"  # le plus récent
    assert target_field(form, etat, "je vais épeler", hint="nom") == "nom"


def test_mise_en_forme():
    nom = FormField("nom", "Nom", FieldType.STRING)
    med = FormField("traitement", "Traitement", FieldType.STRING)
    assert format_spelled("konan-bédié", nom) == "Konan-Bédié"
    assert format_spelled("n'guessan", nom) == "N'Guessan"
    assert format_spelled("amoxicilline", med) == "amoxicilline"


def test_machine_confirme_refuse_et_abandon():
    st = SpellingState("nom")
    assert spelling_step(st, "K, O, N, E", FR).action == "readback"
    assert spelling_step(st, "oui c'est ça", FR).word == "kone"
    st = SpellingState("nom")
    spelling_step(st, "K, O, N, E", FR)
    pas = spelling_step(st, "non : K, O, N, A, T, E", FR)  # refus + nouvelle épellation
    assert pas.action == "readback" and pas.word == "konate" and st.attempts == 1
    assert spelling_step(st, "non", FR).action == "giveup"
    st = SpellingState("nom")
    assert spelling_step(st, "euh je sais plus", FR).action == "retry"
    assert spelling_step(st, "bof", FR).action == "giveup"


# --- Orchestrateur ----------------------------------------------------------------
class MotsCles:
    async def update(self, texte, form, etat: FormState, *, allow_overwrite=False):
        if "Kwasi" in texte:
            etat.values["nom"] = FieldValue("Kwasi", Confidence.INCERTAIN)
        if "45 ans" in texte:
            etat.values["age"] = FieldValue(45, Confidence.CONFIANT)
        return etat


class EspionEpellation:
    """Session de test qui enregistre la consigne « lettres seulement »."""

    def __init__(self, inner):
        self._inner = inner
        self.modes: list[bool | str] = []  # « reponse » = on attend oui / non

    async def set_spelling_mode(self, on: bool, *, answering: bool = False) -> None:
        self.modes.append("reponse" if on and answering else on)

    def __getattr__(self, nom):
        return getattr(self._inner, nom)


def texte(t):
    return Control({"type": "user_text", "text": t})


async def _executer(messages, max_spellings=2):
    session = LiveSession(account_id=1, form_id="c")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    agent = EspionEpellation(
        await StubSpeechAgent().open(persona="p", voice="v", language=FR)
    )
    conn = FakeConnection(messages)
    uc = RunLiveDialogue(MotsCles(), InMemorySessionResultStore(), sessions,
                         max_questions=3, max_spellings=max_spellings)
    await asyncio.wait_for(uc.execute(conn, agent, _form(), session), timeout=5)
    return conn, agent


def _agent(conn):
    return [m["text"] for m in conn.sent_json if m["type"] == "transcript" and m["speaker"] == "agent"]


def _etapes(conn):
    return [m["etat"] for m in conn.sent_json if m["type"] == "spelling"]


async def test_scenario_confirme():
    conn, agent = await _executer([
        texte("Le patient s'appelle Kwasi, il a 45 ans"),  # nom incertain → épellation
        texte("K, O, U, A, deux S, I"),
        texte("oui c'est ça"),
        texte("oui c'est bon"),  # validation du récap
    ])
    assert _etapes(conn) == ["debut", "relecture", "confirme"]
    dits = _agent(conn)
    assert any("épeler" in t for t in dits)
    assert any("K, O, U, A, deux S, I" in t and "Kouassi" not in t.split(":")[0] for t in dits)
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "termine"
    assert final["form"]["nom"] == {"valeur": "Kouassi", "confiance": "confiant"}
    assert agent.modes == [True, "reponse", False]  # consigne STT activée puis retirée


async def test_scenario_refuse_deux_fois_champ_laisse_incertain():
    conn, agent = await _executer([
        texte("Le patient s'appelle Kwasi, il a 45 ans"),
        texte("K, O, U, A, S, I"),
        texte("non"),
        texte("K, O, U, A, S, S, Y"),
        texte("non ce n'est pas ça"),
        Control({"type": "stop"}),
    ])
    assert _etapes(conn) == ["debut", "relecture", "relecture", "abandon"]
    etats = [m["state"] for m in conn.sent_json if m["type"] == "form_state"]
    assert etats[-1]["nom"]["confiance"] == "incertain"
    assert any("incertain" in t for t in _agent(conn))
    assert agent.modes == [True, "reponse", True, "reponse", False]


async def test_je_vais_epeler_avec_les_lettres_dans_la_foulee():
    conn, _ = await _executer([
        texte("il a 45 ans"),
        texte("je vais épeler le nom : N, apostrophe, G, U, E, deux S, A, N"),
        texte("exact"),
        texte("oui c'est bon"),
    ])
    assert _etapes(conn) == ["debut", "relecture", "confirme"]
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["form"]["nom"]["valeur"] == "N'Guessan"


async def test_plafond_par_session_et_desactivation():
    conn, _ = await _executer([
        texte("il a 45 ans"),
        texte("je vais épeler le nom"), texte("bof"), texte("bof"),  # 1ʳᵉ épellation, abandonnée
        texte("je vais épeler le traitement"),                        # plafond (1) atteint
        Control({"type": "stop"}),
    ], max_spellings=1)
    assert _etapes(conn) == ["debut", "abandon"]
    conn, _ = await _executer([
        texte("Le patient s'appelle Kwasi"), Control({"type": "stop"}),
    ], max_spellings=0)
    assert _etapes(conn) == []
    (q,) = [m for m in conn.sent_json if m["type"] == "agent_question"]
    assert q["kind"] == "clarification"  # sans épellation : simple question de reprise