"""VOX-22.1 — Interruption : la réplique coupée est abandonnée, la réponse suivante n'attend pas."""

from __future__ import annotations

import asyncio
import time
from typing import AsyncIterator

from app.application.ports.speech_agent import AgentTurnEnd, AudioChunk, Transcript
from app.application.ports.stt import SttFinal
from app.domain.entities import LiveSession
from app.domain.value_objects import Language
from app.application.live.orchestrator import RunLiveDialogue
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.sandwich import SandwichSpeechSession
from tests.fakes import InMemorySessionRepo
from tests.test_fillers import FakeStt
from tests.test_orchestrator_latency import BargeInConnection, TalkativeAgent, _form, _NoopExtractor


class LentTts:
    """Chaque phrase dure 20 chunks de 50 ms : une réplique longue à synthétiser."""

    async def stream(self, text: str, voice: str) -> AsyncIterator[bytes]:
        for _ in range(20):
            await asyncio.sleep(0.05)
            yield text.encode()


class Bavard:
    async def opening(self) -> AsyncIterator[str]:
        yield "Bonjour."

    async def reply(self, text: str) -> AsyncIterator[str]:
        yield f"Réponse à {text}."


async def test_interrupt_abandonne_la_replique_et_libere_la_suivante():
    stt = FakeStt()
    s = SandwichSpeechSession(stt=stt, tts=LentTts(), reply=Bavard(), voice="v", language=Language.FR)
    evs: list = []

    async def lire():
        async for ev in s.events():
            evs.append((time.perf_counter(), ev))

    lecteur = asyncio.create_task(lire())
    await asyncio.sleep(0.15)  # la salutation est en cours de synthèse (1 s au total)
    t_coupure = time.perf_counter()
    await s.interrupt()
    await stt.q.put(SttFinal("Martin"))
    await asyncio.sleep(0.3)
    await s.close()
    await asyncio.wait_for(lecteur, 1)

    # La salutation s'arrête tout de suite : fin de tour émise, plus aucun chunk « Bonjour ».
    fin = next(t for t, e in evs if isinstance(e, AgentTurnEnd))
    assert fin - t_coupure < 0.05
    bonjour = [t for t, e in evs if isinstance(e, AudioChunk) and e.data == b"Bonjour."]
    assert bonjour and max(bonjour) < fin
    # La réponse au médecin démarre sans attendre la fin de la salutation (1 s).
    reponse = next(t for t, e in evs if isinstance(e, Transcript) and e.text.startswith("Réponse"))
    assert reponse - t_coupure < 0.2


async def test_interrupt_sans_replique_en_cours_ne_fait_rien():
    stt = FakeStt()
    s = SandwichSpeechSession(stt=stt, tts=LentTts(), reply=Bavard(), voice="v", language=Language.FR)
    await asyncio.sleep(1.2)  # salutation terminée
    await s.interrupt()
    await s.close()


class AgentInterruptible(TalkativeAgent):
    def __init__(self) -> None:
        super().__init__()
        self.interruptions = 0

    async def interrupt(self) -> None:
        self.interruptions += 1


async def test_le_barge_in_abandonne_la_replique_de_l_agent():
    session = LiveSession(account_id=1, form_id="consult")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    agent = AgentInterruptible()
    uc = RunLiveDialogue(
        _NoopExtractor(), InMemorySessionResultStore(), sessions, barge_in=True, barge_in_min_frames=2
    )
    await asyncio.wait_for(uc.execute(BargeInConnection(voiced_frames=3), agent, _form(), session), 5)
    assert agent.interruptions == 1
