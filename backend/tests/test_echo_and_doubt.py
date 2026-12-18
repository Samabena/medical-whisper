"""Test micro du 2026-12-18 : écho de l'agent, transcriptions douteuses, didascalies prononcées."""

from __future__ import annotations

import asyncio
from typing import AsyncIterator

import pytest

from app.application.live.connection import Control
from app.application.live.orchestrator import RunLiveDialogue
from app.application.ports.speech_agent import Transcript
from app.application.ports.stt import SttEndpoint, SttFinal
from app.domain.entities import FormDefinition, FormField, LiveSession
from app.domain.value_objects import FieldType, Language
from app.infrastructure.config import Settings
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.sandwich import (
    SandwichSpeechSession,
    agent_overlap,
    clean_for_tts,
    looks_like_echo,
)
from tests.fakes import InMemorySessionRepo
from tests.test_fillers import FakeStt, FakeTts
from tests.test_orchestrator import FakeConnection, FakeExtractor

# --- Didascalies : jamais prononcées ---------------------------------------------


def test_didascalie_entre_parentheses_jamais_prononcee():
    assert clean_for_tts("(interrompu par le médecin)") == ""
    assert clean_for_tts("Très bien. (interrompu par le médecin)") == "Très bien."
    assert clean_for_tts("[rire] D'accord.") == "D'accord."


def test_phrase_sans_lettre_vide():
    assert clean_for_tts("…") == ""
    assert clean_for_tts("Il a 45 ans.") == "Il a 45 ans."
    assert clean_for_tts("45") == "45"


# --- Écho : mots repris à l'agent ------------------------------------------------

AGENT = set("pourriez vous me preciser le nom du patient".split())


def test_echo_de_la_question_de_l_agent():
    assert looks_like_echo("Pourriez-vous me préciser le nom du patient ?", AGENT)


def test_reponse_du_medecin_n_est_pas_un_echo():
    # Partage « le », « patient »… mais ce sont des mots outils : pas un écho.
    assert not looks_like_echo("Le patient s'appelle Kouamé Yao", AGENT)
    assert agent_overlap("Le patient s'appelle Kouamé Yao", AGENT) < 0.4


def test_un_seul_mot_jamais_un_echo():
    assert agent_overlap("nom", AGENT) == 0.0


class EchoReply:
    """L'agent pose une question à l'ouverture, puis répond « Merci. »."""

    def __init__(self) -> None:
        self.recus: list[str] = []

    async def opening(self) -> AsyncIterator[str]:
        yield "Pourriez-vous me préciser le nom du patient ?"

    async def reply(self, text: str, audio: bytes | None = None) -> AsyncIterator[str]:
        self.recus.append(text)
        yield "Merci."


async def _session_echo(phrase: str, *, echo_tail_s: float = 1.5):
    stt, reply = FakeStt(), EchoReply()
    s = SandwichSpeechSession(
        stt=stt, tts=FakeTts(), reply=reply, voice="v", language=Language.FR,
        echo_tail_s=echo_tail_s,
    )
    evs: list = []

    async def lire():
        async for ev in s.events():
            evs.append(ev)

    lecteur = asyncio.create_task(lire())
    await asyncio.sleep(0.05)  # la question d'ouverture est « jouée »
    await stt.q.put(SttEndpoint())
    await stt.q.put(SttFinal(phrase))
    await asyncio.sleep(0.05)
    await s.close()
    await asyncio.wait_for(lecteur, 1)
    users = [e for e in evs if isinstance(e, Transcript) and e.speaker == "user"]
    return users, reply.recus


async def test_l_echo_de_l_agent_est_ignore():
    users, recus = await _session_echo("Pourriez-vous me préciser le nom du patient")
    assert users == [] and recus == []  # ni transcript, ni réponse de l'agent


async def test_la_reponse_du_medecin_passe():
    users, recus = await _session_echo("Le patient s'appelle Kouamé Yao")
    assert [u.text for u in users] == ["Le patient s'appelle Kouamé Yao"]
    assert not users[0].doubtful
    assert recus == ["Le patient s'appelle Kouamé Yao"]


async def test_transcription_sans_lettre_ignoree():
    users, recus = await _session_echo("...")
    assert users == [] and recus == []
    users, _ = await _session_echo("[silence]")
    assert users == []


async def test_symboles_utiles_gardes():
    users, _ = await _session_echo("Tension 13/8")
    assert users[0].text == "Tension 13/8"


async def test_garde_desactivable():
    users, _ = await _session_echo("Pourriez-vous me préciser le nom du patient", echo_tail_s=0)
    assert len(users) == 1


async def test_lexique_recite_marque_douteux():
    stt, reply = FakeStt(), EchoReply()
    s = SandwichSpeechSession(stt=stt, tts=FakeTts(), reply=reply, voice="v", language=Language.FR)
    evs: list = []

    async def lire():
        async for ev in s.events():
            evs.append(ev)

    lecteur = asyncio.create_task(lire())
    await asyncio.sleep(0.05)
    await stt.q.put(SttFinal("Kouassi Aya", doubtful=True))
    await asyncio.sleep(0.05)
    await s.close()
    await asyncio.wait_for(lecteur, 1)
    users = [e for e in evs if isinstance(e, Transcript) and e.speaker == "user"]
    assert users[0].doubtful


# --- Transcription douteuse : jamais « confiant » ---------------------------------


class AgentDouteux:
    """Agent dont l'unique tour utilisateur est une transcription douteuse."""

    async def events(self):
        yield Transcript("le patient s'appelle Martin", "user", is_final=True, doubtful=True)
        await asyncio.Event().wait()

    async def send_audio(self, frame: bytes) -> None: ...
    async def end_user_turn(self) -> None: ...
    async def close(self) -> None: ...


async def test_valeur_d_une_transcription_douteuse_reste_incertaine():
    form = FormDefinition(
        account_id=1, form_id="consult", titre="Consultation",
        fields=[FormField("nom", "Nom", FieldType.STRING, required=True)],
    )
    session = LiveSession(account_id=1, form_id="consult")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    conn = FakeConnection([])
    uc = RunLiveDialogue(FakeExtractor(), InMemorySessionResultStore(), sessions)

    async def arreter():
        await asyncio.sleep(0.2)
        conn._in.put_nowait(Control({"type": "stop"}))

    asyncio.create_task(arreter())
    await asyncio.wait_for(uc.execute(conn, AgentDouteux(), form, session), timeout=5)

    etats = [m["state"] for m in conn.sent_json if m["type"] == "form_state"]
    assert etats and etats[-1]["nom"]["confiance"] == "incertain"
    assert not any(m["type"] == "awaiting_confirmation" for m in conn.sent_json)


# --- Journal des paroles : jamais en données réelles -------------------------------


def test_log_transcripts_refuse_en_donnees_reelles():
    with pytest.raises(ValueError, match="LOG_TRANSCRIPTS"):
        Settings(
            real_patient_data=True, processing_region="CI", speech_agent="omni",
            log_transcripts=True, jwt_secret="x" * 40,
        )
