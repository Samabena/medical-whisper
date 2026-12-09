"""LIVE-15.1 — dictée en mémoire de session (purgée à la fin) et rattachement `source_turn`."""

from __future__ import annotations

import asyncio

from app.application.live.connection import Control
from app.application.live.orchestrator import RunLiveDialogue
from app.application.live.transcript import SessionTranscript, tag_source_turn
from app.domain.entities import FieldValue, FormDefinition, FormField, FormState, LiveSession
from app.domain.value_objects import Confidence, FieldType, Language
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.stub_agent import ScriptedTurn, StubSpeechAgent
from tests.fakes import InMemorySessionRepo
from tests.test_orchestrator import FakeConnection, FakeExtractor


def test_transcript_numerote_et_formate():
    t = SessionTranscript()
    t.add(1, "agent", "Quel est le nom ?")
    t.add(1, "user", "  Kouassi   Yao ")
    t.add(2, "user", "")  # ignoré
    assert len(t) == 2
    assert t.as_text() == "[tour 1] Agent : Quel est le nom ?\n[tour 1] Médecin : Kouassi Yao"
    assert t.user_text_of_turn(1) == "Kouassi Yao"
    t.clear()
    assert len(t) == 0 and t.as_text() == ""


def test_tag_source_turn_marque_seulement_les_champs_nouveaux_ou_modifies():
    avant = {"nom": FieldValue("Kouassi", Confidence.CONFIANT, source_turn=1)}
    state = FormState(values={
        "nom": avant["nom"],
        "age": FieldValue(45, Confidence.CONFIANT),
    })
    tag_source_turn(avant, state, 3)
    assert state.values["nom"].source_turn == 1  # inchangé : garde son tour d'origine
    assert state.values["age"].source_turn == 3


class TranscriptEspion(SessionTranscript):
    """Capture le contenu juste avant la purge de fin de session."""

    def clear(self) -> None:
        self.avant_purge = self.as_text()
        super().clear()


async def test_orchestrateur_garde_la_dictee_puis_la_purge():
    form = FormDefinition(
        account_id=1, form_id="c", titre="C",
        fields=[FormField("nom", "Nom", FieldType.STRING, required=True),
                FormField("age", "Âge", FieldType.INT, required=True)],
    )
    session = LiveSession(account_id=1, form_id="c")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    agent = StubSpeechAgent(script=[ScriptedTurn("Le patient s'appelle Martin", "Quel âge ?")])
    agent_session = await agent.open(persona="p", voice="v", language=Language.FR)
    conn = FakeConnection([Control({"type": "end_turn"})])
    espion = TranscriptEspion()

    async def stop_plus_tard() -> None:
        while not any(m.get("type") == "form_state" for m in conn.sent_json):
            await asyncio.sleep(0.01)
        conn._in.put_nowait(Control({"type": "stop"}))

    uc = RunLiveDialogue(
        FakeExtractor(), InMemorySessionResultStore(), sessions, transcript_factory=lambda: espion
    )
    stopper = asyncio.create_task(stop_plus_tard())
    await asyncio.wait_for(uc.execute(conn, agent_session, form, session), timeout=5)
    await stopper

    assert "[tour 1] Médecin : Le patient s'appelle Martin" in espion.avant_purge
    assert len(espion) == 0  # rien ne survit à la session
