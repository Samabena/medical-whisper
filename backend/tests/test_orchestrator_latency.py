"""LIVE-7.4 — orchestrateur : déclenchement spéculatif, backchannel, barge-in."""

from __future__ import annotations

import asyncio

from app.application.live.connection import AudioFrame, ClientMessage, Control
from app.application.live.orchestrator import RunLiveDialogue
from app.application.ports.speech_agent import AudioChunk, SpeechEndpoint, Transcript
from app.domain.entities import FieldValue, FormDefinition, FormField, FormState, LiveSession
from app.domain.value_objects import Confidence, FieldType
from app.infrastructure.observability.metrics import InMemoryMetrics
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from tests.fakes import InMemorySessionRepo


def _form() -> FormDefinition:
    return FormDefinition(
        account_id=1,
        form_id="consult",
        titre="Consultation",
        fields=[FormField("nom", "Nom", FieldType.STRING, required=True)],
    )


class FakeConnection:
    def __init__(self, inbound: list[ClientMessage]) -> None:
        self._in: asyncio.Queue[ClientMessage] = asyncio.Queue()
        for m in inbound:
            self._in.put_nowait(m)
        self.sent_json: list[dict] = []
        self.sent_audio: list[bytes] = []
        self.closed = False

    async def receive(self) -> ClientMessage:
        return await self._in.get()

    async def send_audio(self, data: bytes) -> None:
        self.sent_audio.append(data)

    async def send_json(self, msg: dict) -> None:
        self.sent_json.append(msg)

    async def close(self, code: int = 1000) -> None:
        self.closed = True


class FakeExtractor:
    async def update(
        self,
        transcript: str,
        form: FormDefinition,
        partiel: FormState,
        *,
        allow_overwrite: bool = False,
    ) -> FormState:
        if "Martin" in transcript:
            partiel.values["nom"] = FieldValue("Martin", Confidence.CONFIANT)
        return partiel


class PartialThenEndpointAgent:
    """Émet un partiel STABLE puis un SpeechEndpoint, sans transcript final, puis se tarit.

    Permet de vérifier que le déclenchement spéculatif agit sur le partiel stable
    sans attendre le final (LIVE-7.4).
    """

    def __init__(self) -> None:
        self._q: asyncio.Queue = asyncio.Queue()
        self._q.put_nowait(Transcript("le patient s'appelle Martin", "user", stable=True))
        self._q.put_nowait(SpeechEndpoint())
        self._q.put_nowait(None)  # fin des événements (le dialogue s'arrête là)

    async def send_audio(self, frame: bytes) -> None:
        pass

    async def end_user_turn(self) -> None:
        pass

    async def events(self):
        while True:
            ev = await self._q.get()
            if ev is None:
                return
            yield ev

    async def close(self) -> None:
        await self._q.put(None)


async def test_declenchement_speculatif_sur_partiel_stable():
    """Le spéculatif extrait depuis le partiel stable (form_state confiant sans final),
    mais ne change JAMAIS de phase : pas de récap ni de final sur une passe spéculative."""
    form = _form()
    session = LiveSession(account_id=1, form_id="consult")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    results = InMemorySessionResultStore()
    metrics = InMemoryMetrics()

    agent = PartialThenEndpointAgent()
    conn = FakeConnection([])  # tout vient des événements agent
    uc = RunLiveDialogue(
        FakeExtractor(), results, sessions, metrics=metrics,
        speculative_trigger=True, backchannel=True,
    )
    await asyncio.wait_for(uc.execute(conn, agent, form, session), timeout=5)

    # Backchannel immédiat émis, et l'extraction spéculative a rempli le formulaire.
    assert any(m["type"] == "backchannel" for m in conn.sent_json)
    etats = [m for m in conn.sent_json if m["type"] == "form_state"]
    assert etats and etats[-1]["state"]["nom"]["valeur"] == "Martin"
    assert metrics.snapshot()["counters"]["backchannel"] == 1
    # Passe spéculative uniquement (pas de transcript FINAL) ⇒ ni récap, ni final.
    types = [m["type"] for m in conn.sent_json]
    assert "awaiting_confirmation" not in types
    assert "final" not in types


async def test_speculatif_desactive_attend_le_final():
    """Sans spéculatif, un simple partiel stable ne complète pas la session."""
    form = _form()
    session = LiveSession(account_id=1, form_id="consult")
    sessions = InMemorySessionRepo()
    await sessions.add(session)

    agent = PartialThenEndpointAgent()
    conn = FakeConnection([Control({"type": "stop"})])
    uc = RunLiveDialogue(
        FakeExtractor(), InMemorySessionResultStore(), sessions, speculative_trigger=False
    )
    await asyncio.wait_for(uc.execute(conn, agent, form, session), timeout=5)

    # Aucun form_state confiant émis depuis un partiel ⇒ pas de final « termine ».
    assert not any(m.get("type") == "final" and m.get("statut") == "termine" for m in conn.sent_json)


class TalkativeAgent:
    """Agent qui « parle » longtemps (plusieurs AudioChunks) — cible du barge-in."""

    def __init__(self) -> None:
        self._q: asyncio.Queue = asyncio.Queue()
        for _ in range(8):
            self._q.put_nowait(AudioChunk(b"\x00\x00"))

    async def send_audio(self, frame: bytes) -> None:
        pass

    async def end_user_turn(self) -> None:
        pass

    async def events(self):
        while True:
            ev = await self._q.get()
            if ev is None:
                return
            yield ev
            await asyncio.sleep(0.01)  # cadence l'émission

    async def close(self) -> None:
        await self._q.put(None)


# Trame micro « voisée » : PCM16 d'amplitude élevée (RMS ≫ seuil) → détectée comme parole.
_VOICED_FRAME = (b"\x00\x40") * 512  # échantillons 0x4000 = 16384


class BargeInConnection:
    """Délivre des trames micro VOISÉES dès que l'agent parle (VAD → barge-in), puis stoppe."""

    def __init__(self, voiced_frames: int = 3) -> None:
        self.sent_json: list[dict] = []
        self.sent_audio: list[bytes] = []
        self.closed = False
        self._speaking = asyncio.Event()
        self._remaining = voiced_frames

    async def receive(self) -> ClientMessage:
        if self._remaining > 0:
            await self._speaking.wait()  # attend que l'agent parle
            self._remaining -= 1
            return AudioFrame(_VOICED_FRAME)  # parole soutenue → barge-in après N trames
        await asyncio.sleep(0.05)
        return Control({"type": "stop"})

    async def send_audio(self, data: bytes) -> None:
        self.sent_audio.append(data)
        self._speaking.set()

    async def send_json(self, msg: dict) -> None:
        self.sent_json.append(msg)

    async def close(self, code: int = 1000) -> None:
        self.closed = True


class _NoopExtractor:
    async def update(self, transcript, form, partiel, *, allow_overwrite=False):
        return partiel


async def test_barge_in_interrompt_l_agent():
    form = _form()
    session = LiveSession(account_id=1, form_id="consult")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    metrics = InMemoryMetrics()

    agent = TalkativeAgent()
    conn = BargeInConnection(voiced_frames=3)
    uc = RunLiveDialogue(
        _NoopExtractor(),
        InMemorySessionResultStore(),
        sessions,
        metrics=metrics,
        barge_in=True,
        barge_in_min_ms=60,  # 2 trames voisées (32 ms) suffisent (déterministe pour le test)
    )
    await asyncio.wait_for(uc.execute(conn, agent, form, session), timeout=5)

    # Une interruption a été signalée et l'audio agent restant a été coupé.
    assert any(m.get("type") == "interrupted" for m in conn.sent_json)
    assert metrics.snapshot()["counters"]["barge_in"] == 1
    assert len(conn.sent_audio) < 8  # tous les chunks n'ont pas été relayés


class SilenceConnection:
    """Envoie des trames micro SILENCIEUSES pendant que l'agent parle : ne doit PAS couper."""

    def __init__(self, silent_frames: int = 12) -> None:
        self.sent_json: list[dict] = []
        self.sent_audio: list[bytes] = []
        self.closed = False
        self._speaking = asyncio.Event()
        self._remaining = silent_frames

    async def receive(self) -> ClientMessage:
        if self._remaining > 0:
            await self._speaking.wait()  # attend que l'agent parle
            self._remaining -= 1
            return AudioFrame(b"\x00\x00" * 512)  # silence (RMS 0) → aucun barge-in
        await asyncio.sleep(0.05)
        return Control({"type": "stop"})

    async def send_audio(self, data: bytes) -> None:
        self.sent_audio.append(data)
        self._speaking.set()

    async def send_json(self, msg: dict) -> None:
        self.sent_json.append(msg)

    async def close(self, code: int = 1000) -> None:
        self.closed = True


async def test_barge_in_ignore_le_silence():
    """Régression : le micro streame en continu ; les trames silencieuses ne doivent JAMAIS
    couper l'agent (bug historique = coupure dès le premier mot, on n'entendait rien)."""
    form = _form()
    session = LiveSession(account_id=1, form_id="consult")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    metrics = InMemoryMetrics()

    agent = TalkativeAgent()
    conn = SilenceConnection(silent_frames=12)
    uc = RunLiveDialogue(
        _NoopExtractor(),
        InMemorySessionResultStore(),
        sessions,
        metrics=metrics,
        barge_in=True,
        barge_in_min_ms=60,
    )
    await asyncio.wait_for(uc.execute(conn, agent, form, session), timeout=5)

    assert not any(m.get("type") == "interrupted" for m in conn.sent_json)
    assert metrics.snapshot()["counters"].get("barge_in", 0) == 0
