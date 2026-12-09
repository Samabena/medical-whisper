"""INT-16.3 — file des webhooks (mémoire et Redis), réessais, regroupement de form.updated."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import fakeredis
import pytest
from cryptography.fernet import Fernet

from app.application.ports.webhooks import QueuedEvent, SendResult
from app.application.webhooks.delivery import (
    RETRY_DELAYS_S,
    DeliverDueWebhooks,
    mark_superseded,
    next_retry_delay,
)
from app.domain.entities import WebhookDelivery, WebhookEndpoint
from app.domain.value_objects import DeliveryStatus, WebhookMode
from app.infrastructure.security.cipher import FernetSecretCipher
from app.infrastructure.webhooks.queue import InMemoryWebhookQueue, RedisWebhookQueue
from app.infrastructure.webhooks.worker import WebhookWorker
from tests.fakes import InMemoryWebhookDeliveryRepo, InMemoryWebhookEndpointRepo

T0 = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)


def evt(event_id: str, due: datetime = T0, coalesce: str | None = None, type_="session.completed"):
    return QueuedEvent(event_id=event_id, account_id=1, event_type=type_, body=b'{"x":1}',
                       due_at=due, coalesce_key=coalesce)


class FauxExpediteur:
    def __init__(self, reponses: list[SendResult]) -> None:
        self.reponses = list(reponses)
        self.envois: list[tuple[str, list[str], str]] = []

    async def send(self, url, body, secrets, event_id):
        self.envois.append((url, secrets, event_id))
        return self.reponses.pop(0) if self.reponses else SendResult(True, 200)


@pytest.fixture
def cipher():
    return FernetSecretCipher(Fernet.generate_key().decode())


async def _monter(cipher, reponses, *, precedent: str | None = None, events=None, mode=WebhookMode.COMPLET):
    queue = InMemoryWebhookQueue()
    endpoints = InMemoryWebhookEndpointRepo()
    await endpoints.save(WebhookEndpoint(
        account_id=1, url="https://p.ci/hook", secret_chiffre=cipher.encrypt("actuel"),
        secret_precedent_chiffre=cipher.encrypt(precedent) if precedent else None,
        events=events or ["form.updated", "session.completed", "session.incomplete"], mode=mode,
    ))
    deliveries = InMemoryWebhookDeliveryRepo()
    sender = FauxExpediteur(reponses)
    uc = DeliverDueWebhooks(queue, sender, endpoints, deliveries, cipher)
    return queue, deliveries, sender, uc


def test_calendrier_des_reessais():
    assert RETRY_DELAYS_S == (60, 300, 1800, 7200, 43200)
    assert [next_retry_delay(n) for n in range(1, 7)] == [60, 300, 1800, 7200, 43200, None]


async def test_livre_du_premier_coup_avec_les_deux_secrets_en_rotation(cipher):
    queue, deliveries, sender, uc = await _monter(cipher, [], precedent="ancien")
    await queue.push(evt("e1"))
    assert await uc.execute(T0) == 1
    assert sender.envois == [("https://p.ci/hook", ["actuel", "ancien"], "e1")]
    d = await deliveries.get_by_event_id("e1")
    assert (d.statut, d.tentatives) == (DeliveryStatus.DELIVERED, 1)


async def test_suite_de_reessais_puis_abandon(cipher):
    echec = SendResult(False, 503, "HTTP 503")
    queue, deliveries, sender, uc = await _monter(cipher, [echec] * 6)
    await queue.push(evt("e1"))
    now = T0
    await uc.execute(now)
    for delai in RETRY_DELAYS_S:
        d = await deliveries.get_by_event_id("e1")
        assert d.statut is DeliveryStatus.PENDING and d.derniere_erreur == "HTTP 503"
        assert d.prochain_essai == now + timedelta(seconds=delai)
        assert await uc.execute(now + timedelta(seconds=delai - 1)) == 0  # pas encore échu
        now = now + timedelta(seconds=delai)
        assert await uc.execute(now) == 1
    d = await deliveries.get_by_event_id("e1")
    assert (d.statut, d.tentatives) == (DeliveryStatus.ABANDONED, 6)
    assert len(queue) == 0 and len(sender.envois) == 6


async def test_reessai_reussi(cipher):
    queue, deliveries, _, uc = await _monter(cipher, [SendResult(False, None, "délai dépassé")])
    await queue.push(evt("e1"))
    await uc.execute(T0)
    await uc.execute(T0 + timedelta(seconds=60))
    d = await deliveries.get_by_event_id("e1")
    assert (d.statut, d.tentatives, d.derniere_erreur) == (DeliveryStatus.DELIVERED, 2, "")


async def test_form_updated_seul_le_dernier_etat_est_garde(cipher):
    queue, deliveries, sender, uc = await _monter(cipher, [SendResult(False, 500, "HTTP 500")])
    await queue.push(evt("v1", coalesce="s1:form.updated", type_="form.updated"))
    await uc.execute(T0)  # échec : v1 reprogrammé à T0+60
    await deliveries.add(WebhookDelivery(event_id="v2", account_id=1, event_type="form.updated"))
    remplaces = await queue.push(evt("v2", due=T0 + timedelta(seconds=5),
                                     coalesce="s1:form.updated", type_="form.updated"))
    assert remplaces == ["v1"]
    await mark_superseded(deliveries, remplaces, T0)
    await uc.execute(T0 + timedelta(seconds=120))
    assert [e[2] for e in sender.envois] == ["v1", "v2"]  # v1 n'est jamais rejoué
    assert (await deliveries.get_by_event_id("v1")).statut is DeliveryStatus.SUPERSEDED
    assert (await deliveries.get_by_event_id("v2")).statut is DeliveryStatus.DELIVERED


async def test_webhook_supprime_ou_evenement_non_voulu_abandonne(cipher):
    queue, deliveries, sender, uc = await _monter(cipher, [], events=["session.completed"])
    await queue.push(evt("e1", type_="session.incomplete"))
    await uc.execute(T0)
    d = await deliveries.get_by_event_id("e1")
    assert d.statut is DeliveryStatus.ABANDONED and d.derniere_erreur == "webhook désactivé"
    assert sender.envois == []


async def test_worker_vide_la_fenetre_courante(cipher):
    queue, _, sender, uc = await _monter(cipher, [])
    for i in range(30):
        await queue.push(evt(f"e{i}"))
    worker = WebhookWorker(lambda now: uc.execute(now, limit=7), clock=lambda: T0)
    assert await worker.run_once() == 30
    assert len(sender.envois) == 30


# --- File Redis (fakeredis) ----------------------------------------------------
@pytest.fixture
def redis_queue():
    return RedisWebhookQueue(fakeredis.FakeAsyncRedis())


async def test_redis_push_pop_dans_l_ordre_des_echeances(redis_queue):
    await redis_queue.push(evt("tard", due=T0 + timedelta(seconds=10)))
    await redis_queue.push(evt("tot", due=T0))
    assert [e.event_id for e in await redis_queue.pop_due(T0)] == ["tot"]
    (e,) = await redis_queue.pop_due(T0 + timedelta(seconds=10))
    assert (e.event_id, e.body, e.due_at) == ("tard", b'{"x":1}', T0 + timedelta(seconds=10))
    assert await redis_queue.pop_due(T0 + timedelta(days=1)) == []


async def test_redis_regroupement_et_prise_de_possession(redis_queue):
    assert await redis_queue.push(evt("v1", coalesce="s1")) == []
    assert await redis_queue.push(evt("v2", coalesce="s1")) == ["v1"]
    (e,) = await redis_queue.pop_due(T0)
    assert e.event_id == "v2" and e.coalesce_key == "s1"
    # Après livraison, un nouvel état n'évince rien (le pointeur a été nettoyé).
    assert await redis_queue.push(evt("v3", coalesce="s1")) == []
