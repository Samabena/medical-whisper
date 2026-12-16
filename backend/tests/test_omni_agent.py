"""Agent vocal Omni (VOX-14.5) : Silero VAD → Qwen3-Omni → TTS, avec des fakes.

VAD = vraie machine à états (`VadEndpointer`) sur un faux modèle (trame non nulle = parole) ;
transcripteur Omni, réponse et TTS simulés. Dernier test : l'orchestrateur, inchangé, mène
un dialogue complet sur cet agent.
"""

from __future__ import annotations

import array
import asyncio
from typing import AsyncIterator

import pytest

from app.application.forms.prompt_builder import recites_terms
from app.application.live.connection import AudioFrame
from app.application.live.orchestrator import RunLiveDialogue
from app.application.live.spelling_mode import is_respelling
from app.application.ports.llm import LlmError, LlmUnavailableError
from app.application.ports.speech_agent import (
    LLM_UNAVAILABLE,
    AgentTurnEnd,
    AudioChunk,
    SpeechAgentPort,
    SpeechEndpoint,
    SpeechError,
    Transcript,
)
from app.domain.entities import FormDefinition, FormField, LiveSession
from app.domain.value_objects import FieldType, Language
from app.infrastructure.config import Settings
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.factory import build_speech_agent
from app.infrastructure.speech.omni import OmniSpeechAgent, OmniSpeechSession
from app.infrastructure.speech.reply import ScriptedReply
from app.infrastructure.tts.stub import StubTts
from app.infrastructure.vad.silero import FRAME_BYTES, FRAME_MS, VadEndpointer
from tests.fakes import InMemorySessionRepo
from tests.test_orchestrator import FakeConnection, FakeExtractor


# --- Fakes -------------------------------------------------------------------------
def _ms(ms: int, amplitude: int, rate: int = 16_000) -> bytes:
    n = (ms // FRAME_MS) * FRAME_BYTES // 2 * rate // 16_000
    return array.array("h", [amplitude] * n).tobytes()


def voix(ms: int, rate: int = 16_000) -> bytes:
    return _ms(ms, 6000, rate)


def silence(ms: int, rate: int = 16_000) -> bytes:
    return _ms(ms, 0, rate)


class FakeVad:
    """`VadPort` : machine à états réelle, faux modèle (trame non nulle = parole)."""

    def __init__(self) -> None:
        self.sessions: list[VadEndpointer] = []

    def open(self) -> VadEndpointer:
        s = VadEndpointer(prob=lambda trame: 1.0 if any(trame) else 0.0)
        self.sessions.append(s)
        return s


class FakeOmni:
    """Transcripteur Omni simulé : rejoue des textes, garde les appels (audio, consigne)."""

    def __init__(self, *textes: str, delai: float = 0.0, erreur: Exception | None = None) -> None:
        self.textes = list(textes)
        self.appels: list[tuple[int, str]] = []
        self.delai = delai
        self.erreur = erreur
        self.termines = 0

    async def transcribe(self, pcm16k: bytes, *, prompt: str) -> str:
        self.appels.append((len(pcm16k), prompt))
        if self.delai:
            await asyncio.sleep(self.delai)
        if self.erreur is not None:
            raise self.erreur
        self.termines += 1
        return self.textes.pop(0) if self.textes else ""


class ReplyEcoute(ScriptedReply):
    """Réponse scriptée qui garde l'audio reçu (VOX-14.4)."""

    def __init__(self, *replies: str) -> None:
        super().__init__(replies=list(replies), greeting="Bonjour.")
        self.audios: list[bytes | None] = []

    async def reply(self, user_text: str, audio: bytes | None = None) -> AsyncIterator[str]:
        self.audios.append(audio)
        async for bout in super().reply(user_text, audio):
            yield bout


def _agent(omni: FakeOmni, reply: ReplyEcoute | None = None, **kw) -> tuple[OmniSpeechAgent, FakeVad, ReplyEcoute]:
    vad = FakeVad()
    reply = reply or ReplyEcoute("Quel âge a-t-il ?")
    agent = OmniSpeechAgent(
        vad=vad, transcriber=omni, tts=StubTts(),
        reply_factory=lambda persona, language: reply, **kw,
    )
    return agent, vad, reply


async def _collecter(session, jusqu_a, timeout: float = 2.0) -> list:
    """Événements de la session jusqu'à ce que `jusqu_a(events)` soit vrai."""
    events: list = []

    async def lire():
        async for ev in session.events():
            events.append(ev)
            if jusqu_a(events):
                return

    await asyncio.wait_for(lire(), timeout)
    return events


def _user_finals(events) -> list[str]:
    return [e.text for e in events if isinstance(e, Transcript) and e.speaker == "user" and e.is_final]


def _fins_de_tour(n: int):
    return lambda evs: sum(isinstance(e, AgentTurnEnd) for e in evs) >= n


# --- Tests ---------------------------------------------------------------------------
async def test_respecte_le_port():
    agent, _, _ = _agent(FakeOmni())
    assert isinstance(agent, SpeechAgentPort)


async def test_phrase_transcrite_puis_reponse_avec_audio_joint():
    omni = FakeOmni("Le patient s'appelle Kouassi.")
    agent, _, reply = _agent(omni)
    session = await agent.open(persona="p", voice="v", language=Language.FR, hotwords=["Kouassi"])
    await session.send_audio(silence(300) + voix(1000) + silence(1000))
    events = await _collecter(session, _fins_de_tour(2))  # ouverture + réponse

    types = [type(e) for e in events]
    assert types.index(SpeechEndpoint) < next(
        i for i, e in enumerate(events) if isinstance(e, Transcript) and e.speaker == "user"
    )
    assert _user_finals(events) == ["Le patient s'appelle Kouassi."]
    agents = [e.text for e in events if isinstance(e, Transcript) and e.speaker == "agent"]
    assert agents == ["Bonjour.", "Quel âge a-t-il ?"]
    assert any(isinstance(e, AudioChunk) for e in events)
    # L'audio de la phrase (et non tout le flux) est joint à la réponse.
    (audio,) = reply.audios
    assert audio is not None and len(voix(1000)) <= len(audio) < len(silence(300) + voix(1000) + silence(1000))
    await session.close()


async def test_consigne_avec_lexique_du_formulaire():
    omni = FakeOmni("ok")
    agent, _, _ = _agent(omni, terms=lambda mots: mots + ["amoxicilline"])
    session = await agent.open(persona="p", voice="v", language=Language.FR, hotwords=["Kouassi"])
    await session.send_audio(voix(600) + silence(1000))
    await _collecter(session, lambda evs: bool(_user_finals(evs)))
    _, consigne = omni.appels[0]
    assert "Transcris" in consigne and "Kouassi" in consigne and "amoxicilline" in consigne
    await session.close()


async def test_recitation_du_lexique_jamais_transmise():
    """LIVE-20.3 : Omni recopiait le lexique ; « Daouda » et « paludisme » entraient au dossier."""
    lexique = ["Kouassi", "Yao", "Daouda", "paludisme", "toux"]
    omni = FakeOmni("Kouassi, Yao, Daouda, paludisme, toux. Non, il a 52 ans.", "Non, il a 52 ans.")
    agent, _, _ = _agent(omni, terms=lambda mots: lexique)
    session = await agent.open(persona="p", voice="v", language=Language.FR)
    await session.send_audio(voix(600) + silence(1000))
    events = await _collecter(session, lambda evs: bool(_user_finals(evs)))
    assert _user_finals(events) == ["Non, il a 52 ans."]
    assert "Daouda" in omni.appels[0][1] and "Daouda" not in omni.appels[1][1]
    await session.close()


async def test_non_transcrit_en_libelle_est_reecoute_sans_lexique():
    """LIVE-20.3 : « Non » était transcrit « Nom du patient », et le refus du nom perdu."""
    omni = FakeOmni("Nom du patient", "Non.")
    agent, _, _ = _agent(omni, terms=lambda mots: [*mots, "Kouassi"])
    session = await agent.open(persona="p", voice="v", language=Language.FR,
                               hotwords=["Nom du patient", "Âge"])
    await session.send_audio(voix(600) + silence(1000))
    events = await _collecter(session, lambda evs: bool(_user_finals(evs)))
    assert _user_finals(events) == ["Non."] and len(omni.appels) == 2
    await session.close()


async def test_nom_du_lexique_dit_seul_garde_le_lexique():
    omni = FakeOmni("Kouassi.")
    agent, _, _ = _agent(omni, terms=lambda mots: [*mots, "Kouassi"])
    session = await agent.open(persona="p", voice="v", language=Language.FR,
                               hotwords=["Nom du patient"])
    await session.send_audio(voix(600) + silence(1000))
    events = await _collecter(session, lambda evs: bool(_user_finals(evs)))
    assert _user_finals(events) == ["Kouassi."] and len(omni.appels) == 1
    await session.close()


def test_detection_de_recitation():
    termes = ["Nom du patient", "Motif de consultation", "Niveau d'urgence", "faible", "Kouassi", "fièvre", "toux"]
    assert recites_terms("Motif de consultation : Niveau d'urgence : faible, Kouassi", termes)
    assert not recites_terms("Le patient Kouassi a de la fièvre et une toux.", termes)
    assert not recites_terms("Niveau d'urgence faible.", termes)
    assert not recites_terms("", termes) and not recites_terms("Kouassi", ["Kouassi"])


async def test_transcription_speculative_reprise_a_la_fin_de_phrase():
    omni = FakeOmni("Il a quarante-cinq ans.", delai=0.01)
    agent, _, _ = _agent(omni)
    session = await agent.open(persona="p", voice="v", language=Language.FR)
    # Pause courte (spéculation lancée), le temps passe, puis la fin de phrase arrive.
    await session.send_audio(voix(800) + silence(320))
    await asyncio.sleep(0.05)
    await session.send_audio(silence(700))
    events = await _collecter(session, lambda evs: bool(_user_finals(evs)))
    assert _user_finals(events) == ["Il a quarante-cinq ans."]
    assert len(omni.appels) == 1  # une seule transcription : la spéculative
    await session.close()


async def test_reprise_de_parole_annule_la_speculation():
    omni = FakeOmni("phrase entière", delai=0.05)
    agent, _, _ = _agent(omni)
    session = await agent.open(persona="p", voice="v", language=Language.FR)
    await session.send_audio(voix(600) + silence(320))  # pause courte → spéculation
    await asyncio.sleep(0.01)
    await session.send_audio(voix(600) + silence(1000))  # reprise puis vraie fin
    events = await _collecter(session, lambda evs: bool(_user_finals(evs)))
    assert _user_finals(events) == ["phrase entière"]
    assert omni.termines == 1  # la spéculation a été annulée avant de finir
    assert omni.appels[-1][0] > omni.appels[0][0]  # la transcription retenue couvre la reprise
    await session.close()


async def test_toux_courte_jamais_envoyee_a_omni():
    omni = FakeOmni("ne doit pas servir")
    agent, _, _ = _agent(omni)
    session = await agent.open(persona="p", voice="v", language=Language.FR)
    await session.send_audio(silence(200) + voix(160) + silence(1500))
    await asyncio.sleep(0.05)
    assert omni.appels == []
    await session.close()


async def test_micro_a_24_khz_reechantillonne():
    omni = FakeOmni("ok")
    agent, _, _ = _agent(omni, input_rate=24_000)
    session = await agent.open(persona="p", voice="v", language=Language.FR)
    await session.send_audio(voix(1000, 24_000) + silence(1000, 24_000))
    await _collecter(session, lambda evs: bool(_user_finals(evs)))
    longueur, _ = omni.appels[0]
    assert longueur // 2 <= 16_000 * 1.6  # audio passé à 16 kHz (≤ 1,6 s avec pré-roll et traîne)
    await session.close()


async def test_fin_de_tour_explicite_clot_la_phrase():
    omni = FakeOmni("Fin forcée.")
    agent, _, _ = _agent(omni)
    session = await agent.open(persona="p", voice="v", language=Language.FR)
    await session.send_audio(voix(700))  # pas de silence : le VAD attend encore
    await session.end_user_turn()
    events = await _collecter(session, lambda evs: bool(_user_finals(evs)))
    assert _user_finals(events) == ["Fin forcée."]
    await session.close()


async def test_epellation_change_la_consigne_et_le_silence():
    omni = FakeOmni("K, O, U")
    agent, vad, _ = _agent(omni, silence_ms=900, spelling_silence_ms=1500)
    session = await agent.open(persona="p", voice="v", language=Language.FR)
    await session.set_spelling_mode(True)
    assert vad.sessions[0].silence_ms == 1500
    await session.send_audio(voix(500) + silence(1200))  # pause entre deux lettres
    with pytest.raises(asyncio.TimeoutError):  # 1,2 s < 1,5 s : pas encore de fin de phrase
        await _collecter(session, lambda evs: bool(_user_finals(evs)), timeout=0.1)
    await session.send_audio(silence(400))
    await _collecter(session, lambda evs: bool(_user_finals(evs)))
    assert "lettre par lettre" in omni.appels[-1][1]
    await session.set_spelling_mode(False)
    assert vad.sessions[0].silence_ms == 900
    await session.close()


@pytest.mark.parametrize(("ecoutes", "attendu"), [
    (["Oui, c'est bon."], "Oui, c'est bon."),
    (["Non, K, O, N, E"], "Non, K, O, N, E"),
    (["G N A M I E N", "G, N, A, deux M"], "G, N, A, deux M"),  # ré-épelé : réécouté en lettres
])
async def test_reponse_a_la_relecture_des_lettres(ecoutes, attendu):
    """LIVE-20.3 : « Oui, c'est bon » devenait « O, U, I, deux L… » et bloquait la session."""
    omni = FakeOmni(*ecoutes)
    agent, vad, _ = _agent(omni, terms=lambda mots: ["Kouassi"])
    session = await agent.open(persona="p", voice="v", language=Language.FR)
    await session.update_context("état", phase="epellation")
    await session.set_spelling_mode(True, answering=True)
    assert vad.sessions[0].silence_ms == 1500  # pauses entre lettres toujours acceptées
    await session.send_audio(voix(600) + silence(1600))
    events = await _collecter(session, lambda evs: bool(_user_finals(evs)))
    assert _user_finals(events) == [attendu] and len(omni.appels) == len(ecoutes)
    premiere = omni.appels[0][1]
    assert "lettre par lettre" not in premiere and "Kouassi" not in premiere
    await session.close()


def test_ne_confond_pas_phrase_et_epellation():
    assert is_respelling("K, O, N, E") and is_respelling("G N A M I E N")
    for texte in ("Il y a une toux", "Oui, c'est bon", "C'est ça", "Non, K, O, N", ""):
        assert not is_respelling(texte)


async def test_hors_collecte_pas_de_reponse_automatique():
    omni = FakeOmni("Oui c'est correct.")
    agent, _, reply = _agent(omni)
    session = await agent.open(persona="p", voice="v", language=Language.FR)
    await session.update_context("état", phase="recap")
    await session.send_audio(voix(600) + silence(1000))
    await _collecter(session, lambda evs: bool(_user_finals(evs)))
    await asyncio.sleep(0.02)
    assert reply.audios == []
    await session.close()


async def test_gpu_en_panne_pendant_la_transcription():
    omni = FakeOmni(erreur=LlmUnavailableError("connexion refusée"))
    agent, _, _ = _agent(omni)
    session = await agent.open(persona="p", voice="v", language=Language.FR)
    await session.send_audio(voix(600) + silence(1000))
    events = await _collecter(session, lambda evs: any(isinstance(e, SpeechError) for e in evs))
    erreur = next(e for e in events if isinstance(e, SpeechError))
    assert erreur.code == LLM_UNAVAILABLE
    await session.close()


async def test_requete_refusee_perd_la_phrase_pas_la_session():
    omni = FakeOmni(erreur=LlmError("audio trop long"))
    agent, _, _ = _agent(omni)
    session = await agent.open(persona="p", voice="v", language=Language.FR)
    await session.send_audio(voix(600) + silence(1000))
    await asyncio.sleep(0.05)
    omni.erreur = None
    omni.textes = ["Deuxième phrase."]
    await session.send_audio(voix(600) + silence(1000))
    events = await _collecter(session, lambda evs: bool(_user_finals(evs)))
    assert _user_finals(events) == ["Deuxième phrase."]
    assert not any(isinstance(e, SpeechError) for e in events)
    await session.close()


def test_factory_omni():
    s = Settings(
        _env_file=None, jwt_secret="x" * 32, admin_password="y",
        speech_agent="omni", llm_url="http://gpu:8080/v1", llm_agent_model="agent",
    )
    agent = build_speech_agent(s)
    assert isinstance(agent, OmniSpeechAgent)
    r = agent.reply_factory("p", Language.FR)
    assert r.attach_audio is True and r.client is agent.transcriber._client  # un seul client
    assert len(agent.terms(["Kouassi"])) > 1  # lexique global ajouté


# --- L'orchestrateur, inchangé, mène un dialogue complet sur l'agent Omni -------------
class ConnexionAudio(FakeConnection):
    """Le « médecin » attend que l'agent ait parlé (ouverture, puis récap) avant chaque phrase."""

    def __init__(self, phrases: list[bytes]) -> None:
        super().__init__([])
        self.phrases = phrases

    def _agent_a_repondu(self) -> bool:
        transcripts = [m for m in self.sent_json if m.get("type") == "transcript"]
        return bool(transcripts) and transcripts[-1]["speaker"] == "agent"

    async def receive(self):
        if not self.phrases:
            await asyncio.Event().wait()  # plus rien à dire : on attend la fin
        while not self._agent_a_repondu():
            await asyncio.sleep(0.01)
        return AudioFrame(self.phrases.pop(0))


async def test_orchestrateur_dialogue_complet_sur_omni():
    form = FormDefinition(
        account_id=1, form_id="consult", titre="Consultation",
        fields=[FormField("nom", "Nom", FieldType.STRING, required=True)],
    )
    session = LiveSession(account_id=1, form_id="consult")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    results = InMemorySessionResultStore()

    omni = FakeOmni("Le patient s'appelle Martin.", "Oui c'est correct.", delai=0.02)
    agent, _, _ = _agent(omni, reply=ReplyEcoute("Noté."))
    agent_session = await agent.open(persona="p", voice="v", language=Language.FR)
    assert isinstance(agent_session, OmniSpeechSession)
    phrase = voix(600) + silence(1000)
    conn = ConnexionAudio([phrase, phrase])

    uc = RunLiveDialogue(FakeExtractor(), results, sessions)
    await asyncio.wait_for(uc.execute(conn, agent_session, form, session), timeout=5)

    finals = [m["text"] for m in conn.sent_json if m.get("type") == "transcript" and m["speaker"] == "user"]
    assert finals[:2] == ["Le patient s'appelle Martin.", "Oui c'est correct."]
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "termine"
    assert final["form"]["nom"]["valeur"] == "Martin"
