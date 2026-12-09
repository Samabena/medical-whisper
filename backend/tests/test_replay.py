"""INNO-19.1 — réécoute : tampon purgé, plafond respecté, aucun audio en base ni dans un webhook."""

from __future__ import annotations

import asyncio
import base64
import json

from app.application.live.audio_buffer import AudioBuffer
from app.application.live.connection import AudioFrame, Control
from app.application.live.orchestrator import RunLiveDialogue
from app.domain.entities import FormDefinition, FormField, LiveSession
from app.domain.value_objects import FieldType, Language
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.stub_agent import ScriptedTurn, StubSpeechAgent
from tests.fakes import InMemorySessionRepo
from tests.test_orchestrator import FakeExtractor
from tests.test_questions import ConnexionRythmee
from tests.test_webhook_events import EvenementsEspion


# --- Tampon ------------------------------------------------------------------------
def test_tampon_par_tour_et_plafond_par_tour():
    b = AudioBuffer(max_total_bytes=100, max_turn_bytes=10)
    b.append(b"\x01" * 6)
    b.append(b"\x02" * 8)  # 14 octets : on garde les 10 derniers (fin du passage)
    b.seal(1)
    assert b.get(1) == b"\x01" * 2 + b"\x02" * 8
    assert b.get(2) is None and b.get(None) is None


def test_plafond_total_evince_les_plus_anciens():
    b = AudioBuffer(max_total_bytes=24, max_turn_bytes=10)
    for tour in range(1, 5):
        b.append(bytes([tour]) * 10)
        b.seal(tour)
        assert b.size <= 24
    assert b.turns() == [3, 4]


def test_purge_et_desactivation():
    b = AudioBuffer(1000, 100)
    b.append(b"\x00" * 50)
    b.seal(1)
    b.append(b"\x00" * 20)
    b.clear()
    assert b.size == 0 and b.turns() == []
    off = AudioBuffer(0, 0)
    off.append(b"\x00" * 50)
    off.seal(1)
    assert not off.enabled and off.size == 0


# --- Orchestrateur ----------------------------------------------------------------
class ResultatsEspion(InMemorySessionResultStore):
    def __init__(self):
        super().__init__()
        self.sauvegardes: list[dict] = []

    async def save(self, session_id, payload, *args, **kw):
        self.sauvegardes.append(payload)
        return await super().save(session_id, payload, *args, **kw)


VOIX = b"\x10\x20" * 240  # une trame PCM16 de 10 ms


def _form():
    return FormDefinition(account_id=1, form_id="c", titre="C",
                          fields=[FormField("nom", "Nom", FieldType.STRING, required=True)])


async def _executer(messages, results, events=None):
    session = LiveSession(account_id=1, form_id="c")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    agent = await StubSpeechAgent(script=[
        ScriptedTurn("Le patient s'appelle Martin", "Merci"),
        ScriptedTurn("oui c'est bon", "Parfait"),
    ]).open(persona="p", voice="v", language=Language.FR)
    conn = ConnexionRythmee(messages)
    uc = RunLiveDialogue(FakeExtractor(), results, sessions, events=events,
                         replay_max_bytes=100_000, replay_turn_bytes=10_000)
    await asyncio.wait_for(uc.execute(conn, agent, _form(), session), timeout=5)
    return conn


async def test_reecoute_du_tour_source_puis_purge_au_final():
    results, espion = ResultatsEspion(), EvenementsEspion()
    conn = await _executer([
        (0, AudioFrame(VOIX)), (0, AudioFrame(VOIX)),
        (0, Control({"type": "end_turn"})),  # tour 1 : « Martin »
        (0.1, Control({"type": "replay_request", "champ": "nom"})),  # clic « Réécouter »
        (0, Control({"type": "replay_request", "champ": "inconnu"})),
        (0, Control({"type": "end_turn"})),  # « oui c'est bon » → final
    ], results, espion)
    reponses = [m for m in conn.sent_json if m["type"] == "replay_audio"]
    assert reponses[0]["available"] and reponses[0]["turn"] == 1
    assert base64.b64decode(reponses[0]["audio"]) == VOIX * 2
    assert reponses[0]["sample_rate"] == 16_000
    assert reponses[1] == {"type": "replay_audio", "champ": "inconnu", "turn": None,
                           "available": False, "sample_rate": 16_000, "audio": None}
    # Aucun audio dans ce qui sort de la session : résultat stocké, final, webhooks.
    sorties = json.dumps(results.sauvegardes) + json.dumps(espion.fins) + json.dumps(espion.updates)
    sorties += json.dumps([m for m in conn.sent_json if m["type"] in ("final", "form_state")])
    assert "audio" not in sorties and base64.b64encode(VOIX).decode() not in sorties
