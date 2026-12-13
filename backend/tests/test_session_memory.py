"""VOX-22.5 — Mémoire de session : nom du patient réutilisé, réplique coupée gardée en mémoire."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from app.application.live.context import build_dialogue_context, patient_address
from app.domain.entities import FieldValue, FormDefinition, FormField, FormState
from app.domain.value_objects import Confidence, FieldType, Language
from app.infrastructure.speech.reply import _HistoryReply


def _form(*champs: tuple[str, str]) -> FormDefinition:
    return FormDefinition(
        account_id=1, form_id="f", titre="Consultation",
        fields=[FormField(n, l, FieldType.STRING) for n, l in champs],
    )


def _etat(**valeurs) -> FormState:
    s = FormState()
    for k, v in valeurs.items():
        s.values[k] = FieldValue(v, Confidence.CONFIANT)
    return s


def test_civilite_et_nom():
    form = _form(("nom", "Nom"), ("prenom", "Prénom"), ("sexe", "Sexe"))
    assert patient_address(form, _etat(nom="Kouassi", prenom="Yao", sexe="Masculin"), Language.FR) == "M. Kouassi"
    assert patient_address(form, _etat(nom="Koné", sexe="F"), Language.FR) == "Mme Koné"
    assert patient_address(form, _etat(nom="Koné", prenom="Awa"), Language.FR) == "Awa Koné"


def test_nom_du_medecin_ignore_et_rien_sans_nom():
    form = _form(("nom_medecin", "Nom du médecin"), ("age", "Âge"))
    assert patient_address(form, _etat(nom_medecin="Diallo", age="45"), Language.FR) is None


def test_champs_anglais():
    form = _form(("patient_name", "Patient name"), ("first_name", "First name"))
    assert patient_address(form, _etat(patient_name="Smith", first_name="Ann"), Language.EN) == "Ann Smith"


def test_le_contexte_donne_le_nom_a_l_agent():
    form = _form(("nom", "Nom"), ("age", "Âge"))
    ctx = build_dialogue_context(form, _etat(nom="Kouassi"), Language.FR)
    assert "Le patient : Kouassi." in ctx
    assert "manquant" in ctx  # l'état du formulaire est toujours là
    assert "Le patient :" not in build_dialogue_context(form, _etat(age="45"), Language.FR)


@dataclass
class Lent(_HistoryReply):
    persona: str = "Awa"
    language: Language = Language.FR

    def __post_init__(self) -> None:
        self._init_history()

    async def _generate(self, messages):
        yield "Quel est son"
        await asyncio.sleep(5)
        yield " âge ?"


async def test_replique_interrompue_gardee_en_memoire():
    r = Lent()

    async def parler():
        async for _ in r.reply("Il s'appelle Kouassi"):
            pass

    t = asyncio.create_task(parler())
    await asyncio.sleep(0.05)
    t.cancel()  # barge-in (VOX-22.1)
    await asyncio.gather(t, return_exceptions=True)
    assert r._messages[-1] == {
        "role": "assistant", "content": "Quel est son … (interrompu par le médecin)"
    }
