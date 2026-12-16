"""LIVE-7.1/7.2 — endpoint WebSocket live de bout en bout (auth jeton + dialogue stub)."""

from __future__ import annotations

from tests.fakes import InMemoryAuditRepo  # API-24.6 : trace de fin de session

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.domain.entities import (
    Account,
    FieldValue,
    FormDefinition,
    FormField,
    FormState,
    LiveSession,
)
from app.domain.value_objects import Confidence, FieldType, Language
from app.infrastructure.live.replay_guard import InMemoryReplayGuard
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.security.jwt_tokens import JwtTokenService
from app.infrastructure.speech.stub_agent import ScriptedTurn, StubSpeechAgent
from app.interface import deps
from app.interface.main import create_app
from tests.fakes import InMemoryAccountRepo, InMemoryFormRepo, InMemorySessionRepo


class FakeExtractor:
    async def update(
        self,
        transcript: str,
        form: FormDefinition,
        partiel: FormState,
        *,
        allow_overwrite: bool = False,
    ) -> FormState:
        if "Kouassi" in transcript:
            partiel.values["nom"] = FieldValue("Kouassi", Confidence.CONFIANT)
        return partiel


def _setup() -> SimpleNamespace:
    accounts, forms, sessions = InMemoryAccountRepo(), InMemoryFormRepo(), InMemorySessionRepo()
    results, replay = InMemorySessionResultStore(), InMemoryReplayGuard()
    tokens = JwtTokenService("x" * 40)

    async def go():
        account = await accounts.add(Account(nom="App", email_contact="a@ex.com", langue=Language.FR))
        await forms.add(
            FormDefinition(
                account_id=account.id,
                form_id="consult",
                titre="Consultation",
                fields=[FormField("nom", "Nom", FieldType.STRING, required=True)],
            )
        )
        session = LiveSession(account_id=account.id, form_id="consult")
        await sessions.add(session)
        return session

    session = asyncio.run(go())
    token = tokens.mint(session.id, 60).token

    app = create_app()
    app.dependency_overrides[deps.account_repo] = lambda: accounts
    app.dependency_overrides[deps.form_repo] = lambda: forms
    app.dependency_overrides[deps.session_repo] = lambda: sessions
    app.dependency_overrides[deps.audit_repo] = lambda: InMemoryAuditRepo()
    app.dependency_overrides[deps.result_store] = lambda: results
    app.dependency_overrides[deps.replay_guard] = lambda: replay
    app.dependency_overrides[deps.token_service] = lambda: tokens
    app.dependency_overrides[deps.extractor] = lambda: FakeExtractor()
    app.dependency_overrides[deps.speech_agent] = lambda: StubSpeechAgent(
        script=[
            ScriptedTurn("Le patient s'appelle Kouassi", "Merci"),
            ScriptedTurn("oui c'est bon", "Parfait"),  # validation vocale du récap
        ]
    )
    return SimpleNamespace(app=app, session=session, token=token, results=results)


def _recevoir_jusqu_au_final(ws, limite: int = 30) -> dict | None:
    for _ in range(limite):
        m = ws.receive()
        if m.get("bytes") is not None:
            continue  # audio agent
        texte = m.get("text")
        if texte:
            msg = json.loads(texte)
            if msg["type"] == "final":
                return msg
    return None


def test_dialogue_live_remplit_le_formulaire():
    s = _setup()
    client = TestClient(s.app)
    with client.websocket_connect(f"/v1/live/{s.session.id}?token={s.token}") as ws:
        ws.send_bytes(b"\x01\x02")
        ws.send_text(json.dumps({"type": "end_turn"}))
        ws.send_text(json.dumps({"type": "end_turn"}))  # 2e tour : « oui c'est bon »
        final = _recevoir_jusqu_au_final(ws)

    assert final is not None
    assert final["form"]["nom"]["valeur"] == "Kouassi"
    assert asyncio.run(s.results.get(s.session.id))["formulaire"]["nom"]["valeur"] == "Kouassi"


def test_consommation_enregistree_a_la_fin():
    """API-24.6 : ouverture, fin, secondes d'audio reçues et trace d'audit, sans l'audio."""
    s = _setup()
    audit = InMemoryAuditRepo()
    s.app.dependency_overrides[deps.audit_repo] = lambda: audit
    client = TestClient(s.app)
    with client.websocket_connect(f"/v1/live/{s.session.id}?token={s.token}") as ws:
        ws.send_bytes(b"\x00\x00" * 16000)  # 1 s de PCM16 à 16 kHz
        ws.send_text(json.dumps({"type": "end_turn"}))
        ws.send_text(json.dumps({"type": "end_turn"}))
        assert _recevoir_jusqu_au_final(ws) is not None

    session = s.session
    assert session.ouverte_a is not None and session.terminee_a >= session.ouverte_a
    assert session.audio_secondes == 1.0
    fin = asyncio.run(audit.list_for_account(session.account_id))[0]
    assert fin.action == "session.ended" and fin.acteur == "systeme"
    assert fin.details["statut"] == "completed" and fin.details["audio_s"] == 1.0


def test_chaque_reponse_publie_son_budget_de_latence():
    """LIVE-20.2 : avant le premier son de l'agent, un message `metrics` détaille le tour."""
    s = _setup()
    client = TestClient(s.app)
    messages = []
    with client.websocket_connect(f"/v1/live/{s.session.id}?token={s.token}") as ws:
        ws.send_bytes(b"\x01\x02")
        ws.send_text(json.dumps({"type": "end_turn"}))
        for _ in range(30):
            m = ws.receive()
            if m.get("text"):
                msg = json.loads(m["text"])
                messages.append(msg)
                if msg["type"] == "metrics":
                    break
        ws.send_text(json.dumps({"type": "stop"}))

    metrics = [m for m in messages if m["type"] == "metrics"]
    assert metrics, [m["type"] for m in messages]
    budget = metrics[0]
    assert set(budget) == {
        "type", "endpoint_to_transcript_ms", "transcript_to_agent_text_ms", "agent_text_to_audio_ms", "total_ms",
    }
    assert isinstance(budget["total_ms"], int) and budget["total_ms"] >= 0


def test_premier_message_annonce_le_mode_d_ecoute():
    s = _setup()
    client = TestClient(s.app)
    with client.websocket_connect(f"/v1/live/{s.session.id}?token={s.token}") as ws:
        premier = ws.receive_json()
        ws.send_text(json.dumps({"type": "stop"}))
    # Le stub n'a pas de VAD serveur : la console garde son VAD et son end_turn.
    assert premier == {"type": "session_config", "server_vad": False}


def test_agent_omni_demande_le_streaming_continu():
    s = _setup()

    class AgentVadServeur:
        server_vad = True

        def __init__(self, inner):
            self._inner = inner

        async def open(self, **kw):
            return await self._inner.open(**kw)

    stub = s.app.dependency_overrides[deps.speech_agent]()
    s.app.dependency_overrides[deps.speech_agent] = lambda: AgentVadServeur(stub)
    client = TestClient(s.app)
    with client.websocket_connect(f"/v1/live/{s.session.id}?token={s.token}") as ws:
        premier = ws.receive_json()
        ws.send_text(json.dumps({"type": "stop"}))
    assert premier == {"type": "session_config", "server_vad": True}


def test_omni_speech_agent_declare_le_vad_serveur():
    from app.application.ports.speech_agent import server_vad_of
    from app.infrastructure.speech.omni import OmniSpeechAgent
    from app.infrastructure.speech.stub_agent import StubSpeechAgent as Stub

    assert OmniSpeechAgent.server_vad is True
    assert server_vad_of(Stub(script=[])) is False


def test_jeton_invalide_refuse():
    s = _setup()
    client = TestClient(s.app)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/v1/live/{s.session.id}?token=mauvais") as ws:
            ws.receive()


def test_jeton_rejoue_refuse():
    s = _setup()
    client = TestClient(s.app)
    # 1er usage : OK.
    with client.websocket_connect(f"/v1/live/{s.session.id}?token={s.token}") as ws:
        ws.send_text(json.dumps({"type": "stop"}))
    # 2e usage du même jeton : refusé (anti-rejeu).
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/v1/live/{s.session.id}?token={s.token}") as ws:
            ws.receive()
