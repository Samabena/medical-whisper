"""LIVE-12.5 — panne du GPU : message de secours parlé, session « incomplet », métrique."""

from __future__ import annotations

import asyncio
from typing import AsyncIterator

from app.application.live.connection import Control
from app.application.live.orchestrator import RunLiveDialogue
from app.application.ports.llm import LlmUnavailableError
from app.application.ports.speech_agent import LLM_UNAVAILABLE, SpeechError
from app.domain.entities import FormDefinition, FormField, LiveSession
from app.domain.value_objects import FieldType, Language
from app.infrastructure.observability.metrics import InMemoryMetrics
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.reply import ScriptedReply
from app.infrastructure.speech.sandwich import SandwichSpeechAgent
from app.infrastructure.stt.stub import StubSttStream
from app.infrastructure.tts.stub import StubTts
from tests.fakes import InMemorySessionRepo
from tests.test_orchestrator import FakeConnection, FakeExtractor


class GpuEnPanne(ScriptedReply):
    """Ouverture OK, puis le GPU tombe au premier tour."""

    async def reply(self, user_text: str) -> AsyncIterator[str]:
        raise LlmUnavailableError("connexion refusée")
        yield  # pragma: no cover — fait de la méthode un générateur async


def _form() -> FormDefinition:
    return FormDefinition(
        account_id=1,
        form_id="consult",
        titre="Consultation",
        fields=[FormField("nom", "Nom", FieldType.STRING, required=True)],
    )


async def _executer(agent_session, conn, **kwargs):
    session = LiveSession(account_id=1, form_id="consult")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    results = InMemorySessionResultStore()
    metrics = InMemoryMetrics()
    uc = RunLiveDialogue(FakeExtractor(), results, sessions, metrics=metrics, **kwargs)
    await asyncio.wait_for(uc.execute(conn, agent_session, _form(), session), timeout=5)
    return session, results, metrics


async def test_sandwich_gpu_en_panne_previent_puis_clot_en_incomplet():
    agent = SandwichSpeechAgent(
        stt_stream=StubSttStream(utterances=["Le patient s'appelle Martin"]),
        tts=StubTts(),
        reply_factory=lambda persona, language: GpuEnPanne(greeting="Bonjour"),
    )
    agent_session = await agent.open(persona="p", voice="v", language=Language.FR)
    conn = FakeConnection([Control({"type": "end_turn"})])

    session, results, metrics = await _executer(agent_session, conn)

    erreur = next(m for m in conn.sent_json if m["type"] == "error")
    assert erreur["code"] == LLM_UNAVAILABLE
    # Le message de secours est prononcé (transcript agent + audio TTS) AVANT le final.
    textes_agent = [
        m["text"] for m in conn.sent_json if m["type"] == "transcript" and m["speaker"] == "agent"
    ]
    assert any("indisponible" in t for t in textes_agent)
    types = [m["type"] for m in conn.sent_json]
    assert types.index("error") < types.index("final")
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "incomplet"
    # Les données déjà extraites sont conservées.
    assert final["form"]["nom"]["valeur"] == "Martin"
    assert (await results.get(session.id))["statut"] == "incomplet"
    assert metrics.snapshot()["counters"]["llm_unavailable_total"] == 1
    assert conn.closed


class SessionSansVoix:
    """Agent sans `say` (pas de TTS) : la panne clôt immédiatement."""

    def __init__(self, avec_say: bool = False) -> None:
        self.closed = False

    async def send_audio(self, frame: bytes) -> None: ...
    async def end_user_turn(self) -> None: ...

    async def events(self):
        yield SpeechError("GPU injoignable", code=LLM_UNAVAILABLE)
        await asyncio.Event().wait()  # plus rien ensuite

    async def close(self) -> None:
        self.closed = True


async def test_agent_sans_voix_clot_directement():
    conn = FakeConnection([])
    _, _, metrics = await _executer(SessionSansVoix(), conn)
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "incomplet"
    assert metrics.snapshot()["counters"]["llm_unavailable_total"] == 1


class SessionMuette(SessionSansVoix):
    """`say` accepté mais aucune fin de tour n'arrive : le délai de secours clôt la session."""

    def __init__(self) -> None:
        super().__init__()
        self.dits: list[str] = []

    async def say(self, text: str) -> None:
        self.dits.append(text)


async def test_delai_de_secours_clot_si_le_message_ne_finit_pas():
    agent = SessionMuette()
    conn = FakeConnection([])
    await _executer(agent, conn, fallback_timeout_s=0.05)
    assert agent.dits and "indisponible" in agent.dits[0]
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "incomplet"


async def test_autre_erreur_garde_le_comportement_existant():
    class SessionErreur(SessionSansVoix):
        async def events(self):
            yield SpeechError("boom")

    conn = FakeConnection([])
    await _executer(SessionErreur(), conn)
    erreurs = [m for m in conn.sent_json if m["type"] == "error"]
    # SEC-25.3 : message générique ; le détail (« boom ») reste dans les journaux.
    assert len(erreurs) == 1 and "boom" not in erreurs[0]["message"]
    assert not any(m["type"] == "final" for m in conn.sent_json)
