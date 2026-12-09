"""LIVE-17.1 — file de questions aux pauses : une à la fois, jamais pendant la parole, « plus tard »."""

from __future__ import annotations

import asyncio
import struct

from app.application.live.connection import AudioFrame, Control
from app.application.live.orchestrator import RunLiveDialogue
from app.application.live.questions import PendingQuestion, QuestionQueue, is_later
from app.domain.entities import FieldValue, FormDefinition, FormField, FormState, LiveSession
from app.domain.value_objects import Confidence, FieldType, Language
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.stub_agent import StubSpeechAgent
from tests.fakes import InMemorySessionRepo
from tests.test_orchestrator import FakeConnection


# --- Logique pure -----------------------------------------------------------------
def test_file_limite_dedoublonnage_et_report_unique():
    q = QuestionQueue(limit=2)
    a, b, c = (PendingQuestion(k, k, field=k) for k in ("a", "b", "c"))
    assert q.add(a) and not q.add(a)  # dédoublonnée
    q.add(b), q.add(c)
    assert q.pop_ready() is a
    q.defer(a)
    q.discard_field("b")  # b devenu confiant : retirée
    assert q.pop_ready() is c
    assert q.exhausted and q.pop_ready() is None and q.pop_deferred() is None


def test_file_desactivee():
    q = QuestionQueue(limit=0)
    assert not q.enabled and not q.add(PendingQuestion("a", "a"))


def test_is_later():
    for t in ("Plus tard", "on verra après", "pas maintenant s'il vous plaît", "On y reviendra"):
        assert is_later(t, Language.FR), t
    assert is_later("later please", Language.EN)
    assert not is_later("Kouassi", Language.FR)
    assert not is_later("il a pris son traitement après le repas, tension douze huit, pouls 80", Language.FR)


# --- Orchestrateur ----------------------------------------------------------------
class MotsCles:
    """« Kwasi » → nom incertain ; « Kouassi » → confiant ; « 45 ans » → âge confiant."""

    async def update(self, texte, form, etat: FormState, *, allow_overwrite=False):
        if "Kwasi" in texte:
            etat.values["nom"] = FieldValue("Kwasi", Confidence.INCERTAIN)
        if "Kouassi" in texte:
            etat.values["nom"] = FieldValue("Kouassi", Confidence.CONFIANT)
        if "45 ans" in texte:
            etat.values["age"] = FieldValue(45, Confidence.CONFIANT)
        return etat


class ConnexionRythmee(FakeConnection):
    """Messages entrants espacés : (délai en secondes, message)."""

    def __init__(self, inbound):
        super().__init__([])
        self._plan = list(inbound)

    async def receive(self):
        if not self._plan:
            await asyncio.sleep(3600)
        delai, msg = self._plan.pop(0)
        await asyncio.sleep(delai)
        return msg


def _form():
    return FormDefinition(account_id=1, form_id="c", titre="C", fields=[
        FormField("nom", "Nom", FieldType.STRING, required=True),
        FormField("age", "Âge", FieldType.INT, required=True),
    ])


def texte(t):
    return Control({"type": "user_text", "text": t})


async def _executer(conn, max_questions=3, **kw):
    session = LiveSession(account_id=1, form_id="c")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    agent = await StubSpeechAgent().open(persona="p", voice="v", language=Language.FR)
    uc = RunLiveDialogue(MotsCles(), InMemorySessionResultStore(), sessions,
                         max_questions=max_questions, **kw)
    await asyncio.wait_for(uc.execute(conn, agent, _form(), session), timeout=5)
    return conn


def questions(conn):
    return [m for m in conn.sent_json if m["type"] == "agent_question"]


async def test_question_posee_a_la_pause_puis_resolue():
    conn = await _executer(FakeConnection([
        texte("Le patient s'appelle Kwasi"), texte("Kouassi"), texte("45 ans"), texte("oui"),
    ]))
    (q,) = questions(conn)
    assert q["champ"] == "nom" and "nom" in q["text"].lower()
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "termine" and final["form"]["nom"]["valeur"] == "Kouassi"


async def test_aucune_question_pendant_que_l_utilisateur_parle():
    voix = AudioFrame(struct.pack("<240h", *([8000, -8000] * 120)))
    conn = ConnexionRythmee([
        (0, voix),                                 # l'utilisateur parle…
        (0, texte("Le patient s'appelle Kwasi")),  # …le tour se termine pendant sa parole
        (0.3, texte("il a 45 ans")),               # pause : la question peut partir
        (0.05, Control({"type": "stop"})),
    ])
    await _executer(conn, speech_hold_s=0.2)
    idx_q = next(i for i, m in enumerate(conn.sent_json) if m["type"] == "agent_question")
    etats = [i for i, m in enumerate(conn.sent_json) if m["type"] == "form_state"]
    assert idx_q > etats[1]  # posée après le 2ᵉ tour, pas pendant la parole du 1er


async def test_plus_tard_reporte_en_fin_de_dictee_avant_la_correction():
    conn = await _executer(FakeConnection([
        texte("Le patient s'appelle Kwasi"),  # → question sur le nom
        texte("plus tard"),                   # reportée
        texte("il a 45 ans"),                 # seul le nom manque → fin de dictée : question reposée
        texte("Kouassi"),
        texte("oui c'est bon"),
    ]))
    qs = questions(conn)
    assert [q["champ"] for q in qs] == ["nom", "nom"]
    textes = [m["type"] for m in conn.sent_json]
    assert textes.index("awaiting_confirmation") > max(
        i for i, m in enumerate(conn.sent_json) if m["type"] == "agent_question"
    )
    assert next(m for m in conn.sent_json if m["type"] == "final")["statut"] == "termine"


async def test_deux_reports_le_champ_reste_incertain():
    conn = await _executer(FakeConnection([
        texte("Le patient s'appelle Kwasi"), texte("plus tard"), texte("45 ans"),
        texte("plus tard"),  # reportée une 2ᵉ fois : abandonnée
        Control({"type": "stop"}),
    ]))
    assert len(questions(conn)) == 2
    assert not any(m["type"] == "awaiting_confirmation" for m in conn.sent_json)


async def test_limite_par_session_et_desactivation():
    conn = await _executer(FakeConnection([
        texte("Le patient s'appelle Kwasi"), Control({"type": "stop"}),
    ]), max_questions=0)
    assert questions(conn) == []
