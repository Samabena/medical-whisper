"""LIVE-20.3 — un nom hors lexique est relu avec ses lettres, confirmé, sinon épelé."""

from __future__ import annotations

import asyncio
import re

import pytest

from app.application.lexicon.phonetic import PhoneticIndex
from app.application.live.confirmation import detect_value_answer
from app.application.live.connection import Control
from app.application.live.orchestrator import RunLiveDialogue
from app.application.live.spelling_mode import merge_spelled
from app.domain.entities import FieldValue, FormDefinition, FormField, LiveSession
from app.domain.value_objects import Confidence, FieldType, Language
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.stub_agent import StubSpeechAgent
from app.infrastructure.stt.lexicon import load_lexicon
from tests.fakes import InMemorySessionRepo
from tests.test_orchestrator import FakeConnection


class Extracteur:
    """Toujours « confiant », comme le vrai ; n'écrase un nom que si on le lui permet."""

    def __init__(self):
        self.textes = []

    async def update(self, texte, form, etat, *, allow_overwrite=False):
        self.textes.append(texte)
        m = re.search(r"(?:s'appelle|c'est) ([A-Z]\w+(?: [A-Z]\w+)?)", texte)
        if m and (allow_overwrite or "nom" not in etat.values):
            etat.values["nom"] = FieldValue(m.group(1), Confidence.CONFIANT)
        if m := re.search(r"(\d+) ans", texte):
            etat.values["age"] = FieldValue(int(m.group(1)), Confidence.CONFIANT)
        return etat


async def _jouer(*textes, max_spellings=2):
    form = FormDefinition(account_id=1, form_id="c", titre="C", fields=[
        FormField("nom", "Nom du patient", FieldType.STRING, required=True),
        FormField("age", "Âge", FieldType.INT, required=True),
    ])
    session = LiveSession(account_id=1, form_id="c")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    agent = await StubSpeechAgent().open(persona="p", voice="v", language=Language.FR)
    conn = FakeConnection(
        [Control({"type": "user_text", "text": t}) for t in textes] + [Control({"type": "stop"})]
    )
    ex = Extracteur()
    uc = RunLiveDialogue(ex, InMemorySessionResultStore(), sessions, max_questions=3,
                         max_spellings=max_spellings, lexicon=PhoneticIndex(load_lexicon().entries))
    await asyncio.wait_for(uc.execute(conn, agent, form, session), timeout=5)
    return conn.sent_json, ex


def _de(msgs, type_):
    return [m for m in msgs if m["type"] == type_]


def _nom(msgs):
    return _de(msgs, "form_state")[-1]["state"]["nom"]


async def test_nom_hors_lexique_relu_avec_ses_lettres_puis_confirme():
    msgs, _ = await _jouer("elle s'appelle Nyamien Akissi", "oui", "elle a 30 ans", "oui c'est bon")
    (q,) = _de(msgs, "agent_question")
    assert q["kind"] == "confirmation"
    assert "N, Y, A, M, I, E, N" in q["text"] and "Nyamien Akissi" in q["text"]
    assert not _de(msgs, "spelling")
    assert _de(msgs, "final")[0]["form"]["nom"]["valeur"] == "Nyamien Akissi"


async def test_non_lance_l_epellation():
    msgs, _ = await _jouer("elle s'appelle Nyamien Akissi", "Non.", "G, N, A, M, I, E, N", "oui",
                           "elle a 30 ans", "oui c'est bon")
    assert [m["etat"] for m in _de(msgs, "spelling")] == ["debut", "relecture", "confirme"]
    assert len(_de(msgs, "agent_question")) == 1  # le nom épelé n'est pas redemandé
    # Seul le mot épelé change : le prénom reste dans le dossier.
    assert _de(msgs, "final")[0]["form"]["nom"]["valeur"] == "Gnamien Akissi"


async def test_non_long_sans_nouveau_nom_lance_l_epellation():
    msgs, _ = await _jouer("elle s'appelle Nyamien Akissi", "non, ce n'est pas comme ça")
    assert [m["etat"] for m in _de(msgs, "spelling")] == ["debut"]
    assert _nom(msgs)["confiance"] == "incertain"


async def test_non_avec_le_bon_nom_corrige_et_relit():
    msgs, _ = await _jouer("elle s'appelle Nyamien Akissi", "non, c'est Zorglon Akissi")
    assert _nom(msgs)["valeur"] == "Zorglon Akissi"
    assert ["Zorglon" in q["text"] for q in _de(msgs, "agent_question")] == [False, True]
    assert not _de(msgs, "spelling")


async def test_oui_suivi_de_dictee_garde_la_suite():
    msgs, ex = await _jouer("elle s'appelle Nyamien Akissi", "oui, elle a 30 ans, ce n'est pas urgent")
    assert _de(msgs, "form_state")[-1]["state"]["age"]["valeur"] == 30
    assert len(ex.textes) == 2 and _de(msgs, "awaiting_confirmation")


async def test_question_ignoree_redemandee_avant_le_recap():
    msgs, _ = await _jouer("elle s'appelle Nyamien Akissi", "elle vient aujourd'hui, elle a 30 ans")
    assert [q["kind"] for q in _de(msgs, "agent_question")] == ["confirmation"] * 2
    assert not _de(msgs, "awaiting_confirmation")


async def test_refus_sans_epellation_possible_laisse_incertain():
    msgs, _ = await _jouer("elle s'appelle Nyamien Akissi", "non", max_spellings=0)
    assert _nom(msgs)["confiance"] == "incertain" and not _de(msgs, "spelling")


@pytest.mark.parametrize(("ancien", "epele", "attendu"), [
    ("Nyamien Akissi", "Gnamien", "Gnamien Akissi"),
    ("Gnamien Akisi", "Akissi", "Gnamien Akissi"),
    ("Nyamien Akissi Marie", "Gnamien", "Gnamien Akissi Marie"),
    ("Nyamien Akissi", "Gnamien Akissi", "Gnamien Akissi"),  # épelé en entier
    ("Nyamien Akissi", "Gnamienakissi", "Gnamienakissi"),  # en entier, sans « espace »
    ("Nyamien Akissi", "Dupont", "Dupont"),  # ne ressemble à rien : on ne devine pas
    ("Nyamien", "Gnamien", "Gnamien"),
    (None, "Gnamien", "Gnamien"),
])
def test_seul_le_mot_epele_est_remplace(ancien, epele, attendu):
    nom = FormField("nom", "Nom du patient", FieldType.STRING)
    assert merge_spelled(ancien, epele, nom) == attendu


def test_un_medicament_epele_est_remplace_en_entier():
    f = FormField("medicament", "Médicament prescrit", FieldType.STRING)
    assert merge_spelled("amoxyciline 1g", "amoxicilline", f) == "amoxicilline"


@pytest.mark.parametrize("nom", ["Kouassi", "Kouassi Yao"])
async def test_nom_du_lexique_jamais_relu(nom):
    msgs, _ = await _jouer(f"il s'appelle {nom}")
    assert not _de(msgs, "agent_question")


@pytest.mark.parametrize(("texte", "attendu"), [
    ("Oui.", "confirme"), ("C'est ça", "confirme"), ("Oui, et ce n'est pas urgent", "confirme"),
    ("Non", "infirme"), ("Ce n'est pas ça", "infirme"), ("oui mais avec un G", "infirme"),
    ("Il vient pour une toux, ce n'est pas urgent", "autre"),
])
def test_reponse_a_la_relecture(texte, attendu):
    assert detect_value_answer(texte, Language.FR) == attendu
