"""VOX-22.3 — Amorces : une réflexion longue est couverte par une courte phrase, pas un blanc."""

from __future__ import annotations

import asyncio
from typing import AsyncIterator

from app.application.ports.speech_agent import AgentTurnEnd, AudioChunk, Backchannel, Transcript
from app.application.ports.stt import SttFinal
from app.domain.value_objects import Language
from app.infrastructure.speech.sandwich import SandwichSpeechSession


class FakeStt:
    def __init__(self) -> None:
        self.q: asyncio.Queue = asyncio.Queue()

    async def events(self):
        while (ev := await self.q.get()) is not None:
            yield ev

    async def send_audio(self, frame: bytes) -> None: ...
    async def end_turn(self) -> None: ...

    async def close(self) -> None:
        await self.q.put(None)


class FakeTts:
    async def stream(self, text: str, voice: str) -> AsyncIterator[bytes]:
        yield f"<{text}>".encode()


class LentReply:
    """Salutation immédiate ; réponse après `delai` secondes de « réflexion »."""

    def __init__(self, delai: float) -> None:
        self.delai = delai

    async def opening(self) -> AsyncIterator[str]:
        yield "Bonjour."

    async def reply(self, text: str) -> AsyncIterator[str]:
        await asyncio.sleep(self.delai)
        yield "Quel âge a le patient ?"


async def _tour(delai: float, *, fillers=("Je note.", "Très bien."), filler_delay_ms=50):
    stt = FakeStt()
    s = SandwichSpeechSession(
        stt=stt, tts=FakeTts(), reply=LentReply(delai), voice="v", language=Language.FR,
        fillers=fillers, filler_delay_ms=filler_delay_ms,
    )
    evs = []

    async def lire():
        async for ev in s.events():
            evs.append(ev)

    lecteur = asyncio.create_task(lire())
    await asyncio.sleep(0.02)  # salutation + amorces pré-synthétisées
    await stt.q.put(SttFinal("Il s'appelle Martin"))
    await asyncio.sleep(delai + 0.1)
    await s.close()
    await asyncio.wait_for(lecteur, 1)
    # On ne garde que le tour utilisateur (après la fin de la salutation).
    debut = next(i for i, e in enumerate(evs) if isinstance(e, AgentTurnEnd))
    return evs[debut + 1:]


async def test_reflexion_longue_couverte_par_une_amorce():
    tour = await _tour(0.3)
    amorces = [e for e in tour if isinstance(e, Backchannel)]
    assert [a.text for a in amorces] == ["Je note."]
    assert amorces[0].audio == "<Je note.>".encode()
    # L'amorce précède la réponse.
    i_amorce = tour.index(amorces[0])
    i_reponse = next(i for i, e in enumerate(tour) if isinstance(e, Transcript) and e.speaker == "agent")
    assert i_amorce < i_reponse


async def test_reponse_rapide_sans_amorce():
    tour = await _tour(0.0, filler_delay_ms=200)
    assert not [e for e in tour if isinstance(e, Backchannel)]
    assert any(isinstance(e, AudioChunk) for e in tour)


async def test_amorces_desactivees_par_defaut():
    tour = await _tour(0.3, fillers=(), filler_delay_ms=0)
    assert not [e for e in tour if isinstance(e, Backchannel)]


async def test_les_amorces_tournent():
    stt = FakeStt()
    s = SandwichSpeechSession(
        stt=stt, tts=FakeTts(), reply=LentReply(0.15), voice="v", language=Language.FR,
        fillers=("Je note.", "Très bien."), filler_delay_ms=50,
    )
    evs = []

    async def lire():
        async for ev in s.events():
            evs.append(ev)

    lecteur = asyncio.create_task(lire())
    await asyncio.sleep(0.02)
    for _ in range(3):
        await stt.q.put(SttFinal("phrase"))
        await asyncio.sleep(0.25)
    await s.close()
    await asyncio.wait_for(lecteur, 1)
    assert [e.text for e in evs if isinstance(e, Backchannel)] == ["Je note.", "Très bien.", "Je note."]
