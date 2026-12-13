"""VOX-22.4 — Mode discret : l'agent se tait, le formulaire se remplit, la parole revient au récap."""

from __future__ import annotations

import asyncio

from app.application.live.connection import AudioFrame, Control
from app.application.live.orchestrator import RunLiveDialogue
from app.domain.entities import LiveSession
from app.domain.value_objects import Language, SessionMode
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from tests.fakes import InMemorySessionRepo
from tests.test_sandwich import FakeConnection, FakeExtractor, _form, _sandwich


async def _dialogue(inbound, utterances, *, attente: float | None = None, mode=SessionMode.GUIDE):
    form = _form()
    session = LiveSession(account_id=1, form_id="consult", mode=mode)
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    agent = _sandwich(utterances, ["RÉPONSE LLM"])
    s = await agent.open(persona="p", voice="fr", language=Language.FR)
    conn = FakeConnection(inbound)
    uc = RunLiveDialogue(FakeExtractor(), InMemorySessionResultStore(), sessions, backchannel=True)
    if attente is None:
        await asyncio.wait_for(uc.execute(conn, s, form, session), timeout=5)
    else:  # dialogue ouvert : on laisse l'agent répondre puis on arrête
        tache = asyncio.create_task(uc.execute(conn, s, form, session))
        await asyncio.sleep(attente)
        await conn._in.put(Control({"type": "stop"}))
        await asyncio.wait_for(tache, timeout=5)
    return conn.sent_json


async def test_mode_discret_l_agent_se_tait_puis_reprend_au_recap():
    msgs = await _dialogue(
        [
            Control({"type": "discreet", "on": True}),
            AudioFrame(b"\x01\x02"),
            Control({"type": "end_turn"}),  # le médecin parle au patient
            Control({"type": "end_turn"}),  # « le patient s'appelle Martin » : formulaire complet
            Control({"type": "end_turn"}),  # validation du récap
        ],
        ["Asseyez-vous, madame", "le patient s'appelle Martin", "oui c'est bon"],
    )
    types = [m["type"] for m in msgs]
    agent = [m["text"] for m in msgs if m["type"] == "transcript" and m["speaker"] == "agent"]
    # Aucune réponse LLM ni accusé pendant le mode discret.
    assert "RÉPONSE LLM" not in " ".join(agent)
    fin_discret = next(i for i, m in enumerate(msgs) if m == {"type": "discreet", "on": False, "reason": "recap"})
    assert "backchannel" not in types[:fin_discret]
    # Le mode est annoncé, puis levé au récap ; le formulaire se remplit et la session se termine.
    discrets = [m for m in msgs if m["type"] == "discreet"]
    assert discrets == [
        {"type": "discreet", "on": True, "reason": "manuel"},
        {"type": "discreet", "on": False, "reason": "recap"},
    ]
    assert types.index("discreet") < types.index("awaiting_confirmation")
    final = next(m for m in msgs if m["type"] == "final")
    assert final["statut"] == "termine" and final["form"]["nom"]["valeur"] == "Martin"


async def test_sans_mode_discret_l_agent_repond():
    msgs = await _dialogue(
        [AudioFrame(b"\x01\x02"), Control({"type": "end_turn"})],
        ["Asseyez-vous, madame"],
        attente=0.3,
    )
    agent = [m["text"] for m in msgs if m["type"] == "transcript" and m["speaker"] == "agent"]
    assert "RÉPONSE LLM" in " ".join(agent)


# --- PROD-23.1 : modes de session -------------------------------------------------------
def _agent_dit(msgs) -> str:
    return " ".join(m["text"] for m in msgs if m["type"] == "transcript" and m["speaker"] == "agent")


async def test_mode_ambiant_silencieux_des_l_ouverture_jusqu_au_recap():
    msgs = await _dialogue(
        [AudioFrame(b"\x01\x02"), Control({"type": "end_turn"}), Control({"type": "end_turn"}),
         Control({"type": "end_turn"})],
        ["Asseyez-vous, madame", "le patient s'appelle Martin", "oui c'est bon"],
        mode=SessionMode.AMBIANT,
    )
    assert msgs[0] == {"type": "discreet", "on": True, "reason": "ambiant"}
    assert "RÉPONSE LLM" not in _agent_dit(msgs)
    assert {"type": "discreet", "on": False, "reason": "recap"} in msgs
    assert next(m for m in msgs if m["type"] == "final")["statut"] == "termine"


async def test_mode_dictee_sans_conversation_ni_accuse():
    msgs = await _dialogue(
        [AudioFrame(b"\x01\x02"), Control({"type": "end_turn"})],
        ["Patient de quarante ans, toux sèche"],
        attente=0.3,
        mode=SessionMode.DICTEE,
    )
    types = [m["type"] for m in msgs]
    assert "RÉPONSE LLM" not in _agent_dit(msgs)
    assert "backchannel" not in types
    assert "discreet" not in types  # la dictée n'est pas le mode discret