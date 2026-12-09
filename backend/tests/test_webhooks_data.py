"""DATA-16.1 — webhooks : invariants du domaine, secret chiffré en base, journal des livraisons."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text

from app.domain.entities import Account, WebhookDelivery, WebhookEndpoint
from app.domain.errors import ValidationError
from app.domain.value_objects import DeliveryStatus, WebhookMode
from app.infrastructure.db.repositories import (
    SqlAccountRepo,
    SqlWebhookDeliveryRepo,
    SqlWebhookEndpointRepo,
)
from app.infrastructure.security.cipher import FernetSecretCipher


@pytest.fixture
def cipher() -> FernetSecretCipher:
    return FernetSecretCipher(Fernet.generate_key().decode())


def test_url_https_obligatoire():
    with pytest.raises(ValidationError):
        WebhookEndpoint(account_id=1, url="http://plateforme.ci/hook", secret_chiffre="x")


def test_form_updated_exige_le_mode_complet():
    with pytest.raises(ValidationError):
        WebhookEndpoint(account_id=1, url="https://p.ci/h", secret_chiffre="x",
                        events=["form.updated"], mode=WebhookMode.LEGER)
    e = WebhookEndpoint(account_id=1, url="https://p.ci/h", secret_chiffre="x",
                        events=["form.updated"], mode=WebhookMode.COMPLET)
    assert e.wants("form.updated") and e.wants("webhook.test")
    assert not e.wants("session.completed")


def test_evenement_inconnu_refuse():
    with pytest.raises(ValidationError):
        WebhookEndpoint(account_id=1, url="https://p.ci/h", secret_chiffre="x", events=["x.y"])


def test_mode_leger_par_defaut_sans_form_updated():
    e = WebhookEndpoint(account_id=1, url="https://p.ci/h", secret_chiffre="x")
    assert e.mode is WebhookMode.LEGER
    assert e.events == ["session.completed", "session.incomplete"]
    e.actif = False
    assert not e.wants("session.completed")


def test_cipher_aller_retour_et_mauvaise_cle(cipher):
    jeton = cipher.encrypt("whsec_abc")
    assert jeton != "whsec_abc" and cipher.decrypt(jeton) == "whsec_abc"
    with pytest.raises(ValueError):
        FernetSecretCipher(Fernet.generate_key().decode()).decrypt(jeton)
    with pytest.raises(ValueError):
        FernetSecretCipher("")


async def test_secret_chiffre_en_base_puis_dechiffre(db_session, cipher):
    compte = await SqlAccountRepo(db_session).add(Account(nom="C", email_contact="c@ex.com"))
    repo = SqlWebhookEndpointRepo(db_session)
    sauve = await repo.save(WebhookEndpoint(
        account_id=compte.id, url="https://p.ci/h", secret_chiffre=cipher.encrypt("whsec_1"),
    ))
    brut = (await db_session.execute(text("SELECT secret_chiffre FROM webhook_endpoints"))).scalar()
    assert "whsec_1" not in brut  # jamais en clair en base
    relu = await repo.get_for_account(compte.id)
    assert cipher.decrypt(relu.secret_chiffre) == "whsec_1"

    # Rotation : remplace le webhook du compte (un seul par compte), garde l'ancien secret.
    relu.secret_precedent_chiffre = relu.secret_chiffre
    relu.secret_chiffre = cipher.encrypt("whsec_2")
    rot = await repo.save(relu)
    assert rot.id == sauve.id
    assert cipher.decrypt(rot.secret_precedent_chiffre) == "whsec_1"

    await repo.delete_for_account(compte.id)
    assert await repo.get_for_account(compte.id) is None


async def test_journal_des_livraisons(db_session):
    compte = await SqlAccountRepo(db_session).add(Account(nom="C", email_contact="d@ex.com"))
    repo = SqlWebhookDeliveryRepo(db_session)
    d = await repo.add(WebhookDelivery(event_id="evt_1", account_id=compte.id,
                                       event_type="session.completed", session_id="s1"))
    d.statut, d.tentatives, d.derniere_erreur = DeliveryStatus.DELIVERED, 2, "HTTP 503"
    await repo.update(d)
    relu = await repo.get_by_event_id("evt_1")
    assert (relu.statut, relu.tentatives, relu.derniere_erreur) == (DeliveryStatus.DELIVERED, 2, "HTTP 503")
    await repo.add(WebhookDelivery(event_id="evt_2", account_id=compte.id, event_type="webhook.test"))
    assert [x.event_id for x in await repo.list_for_account(compte.id)] == ["evt_2", "evt_1"]
