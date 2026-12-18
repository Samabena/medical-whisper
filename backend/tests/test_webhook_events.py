"""INT-16.4 — événements webhook : corps léger/complet, form.updated pendant la dictée, fin de session."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

from app.application.live.connection import Closed, Control
from app.application.live.orchestrator import RunLiveDialogue
from app.application.webhooks.publisher import WebhookPublisher
from app.domain.entities import FormDefinition, FormField, LiveSession, WebhookEndpoint
from app.domain.value_objects import DeliveryStatus, FieldType, Language, WebhookMode
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.stub_agent import ScriptedTurn, StubSpeechAgent
from app.infrastructure.webhooks.queue import InMemoryWebhookQueue
from tests.fakes import (
    InMemorySessionRepo,
    InMemoryWebhookDeliveryRepo,
    InMemoryWebhookEndpointRepo,
)
from tests.test_orchestrator import FakeConnection, FakeExtractor

T0 = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
CLINIQUE = ("Martin", "valeur", "formulaire", "champs")


async def _publisher(mode=WebhookMode.LEGER, events=None):
    endpoints = InMemoryWebhookEndpointRepo()
    await endpoints.save(WebhookEndpoint(
        account_id=1, url="https://p.ci/h", secret_chiffre="chiffre", mode=mode,
        events=events or ["session.completed", "session.incomplete"],
    ))
    deliveries = InMemoryWebhookDeliveryRepo()
    queue = InMemoryWebhookQueue()
    return WebhookPublisher(endpoints, deliveries, queue, clock=lambda: T0), queue, deliveries


async def _corps(queue) -> list[dict]:
    return [json.loads(e.body) for e in await queue.pop_due(T0, limit=100)]


async def test_mode_leger_aucune_donnee_clinique():
    pub, queue, deliveries = await _publisher()
    await pub.session_finished("s1", 1, "consultation", "termine",
                               {"nom": {"valeur": "Martin", "confiance": "confiant"}}, [])
    (corps,) = await _corps(queue)
    assert corps["type"] == "session.completed" and corps["statut"] == "termine"
    assert set(corps) == {"event_id", "type", "created_at", "session_id", "form_id", "statut"}
    assert not any(mot in json.dumps(corps) for mot in CLINIQUE)
    d = await deliveries.get_by_event_id(corps["event_id"])
    assert d.statut is DeliveryStatus.PENDING and d.session_id == "s1"


async def test_mode_complet_porte_le_formulaire_et_les_corrections():
    pub, queue, _ = await _publisher(WebhookMode.COMPLET)
    corrections = [{"champ": "dose", "ancienne": "50 mg", "nouvelle": "500 mg"}]
    await pub.session_finished("s1", 1, "c", "incomplet", {"nom": {"valeur": "Martin"}}, corrections)
    (corps,) = await _corps(queue)
    assert corps["type"] == "session.incomplete"
    assert corps["data"] == {"formulaire": {"nom": {"valeur": "Martin"}}, "corrections": corrections}


async def test_event_id_unique_et_evenement_non_souscrit_ignore():
    pub, queue, _ = await _publisher(events=["session.completed"])
    await pub.session_finished("s1", 1, "c", "termine", {}, [])
    assert await pub.publish(1, "session.incomplete", session_id="s1") is None
    test_id = await pub.send_test(1)  # webhook.test toujours accepté
    ids = [c["event_id"] for c in await _corps(queue)]
    assert len(set(ids)) == 2 and ids[0].startswith("evt_") and ids[1] == test_id
    assert await pub.publish(2, "session.completed") is None  # compte sans webhook


async def test_form_updated_seq_et_regroupement_par_session():
    pub, queue, deliveries = await _publisher(WebhookMode.COMPLET, ["form.updated"])
    await pub.form_updated("s1", 1, "c", {"nom": {"valeur": "Kwasi", "confiance": "confiant"}}, 1)
    await pub.form_updated("s1", 1, "c", {"nom": {"valeur": "Kouassi", "confiance": "confiant"}}, 2)
    await pub.form_updated("s1", 1, "c", {}, 3)  # rien de changé : rien d'envoyé
    (corps,) = await _corps(queue)
    assert corps["data"] == {"seq": 2, "champs": {"nom": {"valeur": "Kouassi", "confiance": "confiant"}}}
    statuts = sorted(d.statut.value for d in await deliveries.list_for_account(1))
    assert statuts == ["pending", "superseded"]


class EvenementsEspion:
    def __init__(self) -> None:
        self.updates: list[tuple[dict, int]] = []
        self.fins: list[tuple[str, dict]] = []

    async def form_updated(self, session_id, account_id, form_id, changes, seq, sandbox=False):
        self.updates.append((changes, seq))

    async def session_finished(self, session_id, account_id, form_id, statut, form, corrections, sandbox=False):
        self.fins.append((statut, form))


def _form():
    return FormDefinition(account_id=1, form_id="c", titre="C",
                          fields=[FormField("nom", "Nom", FieldType.STRING, required=True)])


async def _executer(script, inbound, events):
    session = LiveSession(account_id=1, form_id="c")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    agent_session = await StubSpeechAgent(script=script).open(persona="p", voice="v", language=Language.FR)
    conn = FakeConnection(inbound)
    uc = RunLiveDialogue(FakeExtractor(), InMemorySessionResultStore(), sessions, events=events)
    await asyncio.wait_for(uc.execute(conn, agent_session, _form(), session), timeout=5)
    return conn


async def test_orchestrateur_publie_form_updated_puis_session_completed():
    espion = EvenementsEspion()
    await _executer(
        [ScriptedTurn("Le patient s'appelle Martin", "Merci"), ScriptedTurn("oui c'est bon", "Ok")],
        [Control({"type": "end_turn"}), Control({"type": "end_turn"})], espion,
    )
    [(changes, seq)] = espion.updates
    assert seq == 1
    # PROD-23.2 : la valeur arrive avec sa phrase source et son moment, jamais avec l'audio.
    source = changes["nom"].pop("source")
    assert changes == {"nom": {"valeur": "Martin", "confiance": "confiant"}}
    assert source["phrase"] == "Le patient s'appelle Martin"
    assert source["tour"] == 1 and isinstance(source["t"], float)
    assert "audio" not in source
    assert [s for s, _ in espion.fins] == ["termine"]


async def test_orchestrateur_publie_incomplet_sur_arret_en_collecte():
    espion = EvenementsEspion()
    await _executer([], [Control({"type": "stop"})], espion)
    assert [s for s, _ in espion.fins] == ["incomplet"] and espion.updates == []


async def test_webhook_en_echec_ne_casse_pas_le_dialogue():
    class EnPanne:
        async def form_updated(self, *a, **k):
            raise RuntimeError("redis down")

        async def session_finished(self, *a, **k):
            raise RuntimeError("redis down")

    conn = await _executer(
        [ScriptedTurn("Le patient s'appelle Martin", "Merci"), ScriptedTurn("oui", "Ok")],
        [Control({"type": "end_turn"}), Control({"type": "end_turn"})], EnPanne(),
    )
    assert next(m for m in conn.sent_json if m["type"] == "final")["statut"] == "termine"


async def test_deconnexion_en_recap_publie_non_valide():
    """Connexion déjà perdue : le message `final` ne part pas, mais la plateforme est prévenue."""

    class Coupee(FakeConnection):
        async def send_json(self, msg):
            if msg["type"] == "final":
                raise RuntimeError("websocket fermé")
            await super().send_json(msg)

    espion = EvenementsEspion()
    session = LiveSession(account_id=1, form_id="c")
    sessions, results = InMemorySessionRepo(), InMemorySessionResultStore()
    await sessions.add(session)
    agent = await StubSpeechAgent(script=[]).open(persona="p", voice="v", language=Language.FR)
    conn = Coupee([Control({"type": "user_text", "text": "Le patient s'appelle Martin"}), Closed()])
    uc = RunLiveDialogue(FakeExtractor(), results, sessions, events=espion)
    await asyncio.wait_for(uc.execute(conn, agent, _form(), session), timeout=5)

    assert (await results.get(session.id))["statut"] == "non_valide"
    assert [s for s, _ in espion.fins] == ["non_valide"]


async def test_non_valide_part_en_session_incomplete():
    pub, queue, _ = await _publisher()
    await pub.session_finished("s1", 1, "c", "non_valide", {}, [])
    (corps,) = await _corps(queue)
    assert corps["type"] == "session.incomplete" and corps["statut"] == "non_valide"
