"""LIVE-15.2 — correction finale : règles d'acceptation et transition collecte → correction → récap."""

from __future__ import annotations

import asyncio

import pytest

from app.application.live.connection import Control
from app.application.live.correction import apply_corrections, coerce_value
from app.application.live.orchestrator import RunLiveDialogue
from app.domain.entities import (
    FieldCorrection,
    FieldValue,
    FormDefinition,
    FormField,
    FormState,
    LiveSession,
)
from app.domain.value_objects import Confidence, FieldType, Language
from app.infrastructure.observability.metrics import InMemoryMetrics
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.stub_agent import ScriptedTurn, StubSpeechAgent
from tests.fakes import InMemorySessionRepo
from tests.test_orchestrator import FakeConnection

C, I = Confidence.CONFIANT, Confidence.INCERTAIN  # noqa: E741


def _form() -> FormDefinition:
    return FormDefinition(
        account_id=1, form_id="c", titre="C",
        fields=[
            FormField("nom", "Nom", FieldType.STRING, required=True),
            FormField("dose", "Dose", FieldType.STRING),
            FormField("age", "Âge", FieldType.INT),
            FormField("sexe", "Sexe", FieldType.ENUM, enum_values=["masculin", "féminin"]),
            FormField("date", "Date", FieldType.DATE),
            FormField("medicament", "Médicament", FieldType.STRING),
        ],
    )


def _state(**valeurs: tuple[object, Confidence]) -> FormState:
    return FormState(values={k: FieldValue(v, c, source_turn=1) for k, (v, c) in valeurs.items()})


DICTEE = (
    "[tour 1] Médecin : Patient Kouassi, amoxiciline 50 mg.\n"
    "[tour 4] Médecin : Pardon, la dose est de 500 mg."
)


# --- Règles ------------------------------------------------------------------
def test_contradiction_explicite_corrige_un_champ_confiant():
    state = _state(dose=("50 mg", C))
    nouveau, retenues = apply_corrections(
        _form(), state, [FieldCorrection("dose", "50 mg", "500 mg", "corrigée au tour 4")], DICTEE
    )
    assert nouveau.values["dose"].valeur == "500 mg"
    assert nouveau.values["dose"].confiance is C
    assert nouveau.values["dose"].source_turn == 1
    assert retenues == [FieldCorrection("dose", "50 mg", "500 mg", "corrigée au tour 4")]


def test_champ_confiant_non_contredit_jamais_modifie():
    state = _state(nom=("Kouassi", C))
    nouveau, retenues = apply_corrections(
        _form(), state, [FieldCorrection("nom", "Kouassi", "Konan", "plus probable")], DICTEE
    )
    assert nouveau.values["nom"].valeur == "Kouassi" and retenues == []


def test_champ_incertain_accepte_une_proposition_valide():
    state = _state(nom=("Kwasi", I))
    nouveau, retenues = apply_corrections(
        _form(), state, [FieldCorrection("nom", "Kwasi", "Kouassi", "lexique")], DICTEE
    )
    assert nouveau.values["nom"].valeur == "Kouassi" and nouveau.values["nom"].confiance is C
    assert len(retenues) == 1


def test_format_meme_nombres_accepte_sur_champ_confiant():
    state = _state(date=("12/03/2024", C))
    nouveau, retenues = apply_corrections(
        _form(), state, [FieldCorrection("date", "12/03/2024", "2024-03-12", "ISO", "format")], DICTEE
    )
    assert nouveau.values["date"].valeur == "2024-03-12" and retenues


def test_format_qui_change_les_nombres_est_refuse():
    state = _state(date=("12/03/2024", C))
    _, retenues = apply_corrections(
        _form(), state, [FieldCorrection("date", "12/03/2024", "2024-03-13", "", "format")], DICTEE
    )
    assert retenues == []


def test_lexique_orthographe_acceptee_mais_pas_un_autre_mot():
    state = _state(medicament=("amoxiciline", C))
    ok, r1 = apply_corrections(
        _form(), state, [FieldCorrection("medicament", "amoxiciline", "amoxicilline", "", "lexique")], DICTEE
    )
    assert ok.values["medicament"].valeur == "amoxicilline" and r1
    _, r2 = apply_corrections(
        _form(), state, [FieldCorrection("medicament", "amoxiciline", "paracétamol", "", "lexique")], DICTEE
    )
    assert r2 == []


@pytest.mark.parametrize(
    "proposition",
    [
        FieldCorrection("inconnu", None, "x"),
        FieldCorrection("age", None, "quarante"),  # pas un entier
        FieldCorrection("sexe", None, "autre"),  # hors énumération
        FieldCorrection("nom", None, ""),  # vide
        FieldCorrection("dose", "999 mg", "500 mg"),  # ancienne périmée
    ],
)
def test_propositions_invalides_rejetees(proposition):
    state = _state(dose=("50 mg", I))
    nouveau, retenues = apply_corrections(_form(), state, [proposition], DICTEE)
    assert retenues == [] and nouveau.values == state.values


def test_coercition_des_types():
    f = _form()
    assert coerce_value(f.fields[2], "45") == 45
    assert coerce_value(f.fields[3], "Féminin") == "féminin"
    with pytest.raises(ValueError):
        coerce_value(f.fields[2], 45.5)


# --- Transition dans l'orchestrateur ----------------------------------------
class ExtracteurNom:
    async def update(self, transcript, form, partiel, *, allow_overwrite=False):
        if "Kwasi" in transcript:
            partiel.values["nom"] = FieldValue("Kwasi", I)
        if "oui" not in transcript:
            partiel.values.setdefault("nom", FieldValue("Kwasi", I))
            partiel.values["nom"] = FieldValue(partiel.values["nom"].valeur, C)
        return partiel


class CorrecteurFaux:
    def __init__(self, proposals, erreur: Exception | None = None) -> None:
        self.proposals = proposals
        self.erreur = erreur
        self.dictees: list[str] = []

    async def propose(self, transcript, form, state):
        self.dictees.append(transcript)
        if self.erreur:
            raise self.erreur
        return self.proposals


async def _dialogue(correcteur, phrase="Le patient s'appelle Kwasi"):
    form = FormDefinition(account_id=1, form_id="c", titre="C",
                          fields=[FormField("nom", "Nom", FieldType.STRING, required=True)])
    session = LiveSession(account_id=1, form_id="c")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    results = InMemorySessionResultStore()
    agent = StubSpeechAgent(script=[ScriptedTurn(phrase, "Merci"), ScriptedTurn("oui", "Parfait")])
    agent_session = await agent.open(persona="p", voice="v", language=Language.FR)
    conn = FakeConnection([Control({"type": "end_turn"}), Control({"type": "end_turn"})])
    metrics = InMemoryMetrics()
    uc = RunLiveDialogue(ExtracteurNom(), results, sessions, metrics=metrics, corrector=correcteur)
    await asyncio.wait_for(uc.execute(conn, agent_session, form, session), timeout=5)
    return conn, results, session, metrics


async def test_correction_avant_recap_et_dictee_complete_transmise():
    # « Kwasi » est confiant, mais la dictée dit « Kouassi » : contradiction explicite.
    correcteur = CorrecteurFaux([FieldCorrection("nom", "Kwasi", "Kouassi", "dit plus loin")])
    conn, results, session, metrics = await _dialogue(
        correcteur, "Le patient s'appelle Kwasi, pardon Kouassi"
    )
    assert "[tour 1] Médecin : Le patient s'appelle Kwasi, pardon Kouassi" in correcteur.dictees[0]
    textes = [m.get("text", "") for m in conn.sent_json if m["type"] == "transcript"]
    types = [m["type"] for m in conn.sent_json]
    # Ordre : phrase d'attente (correction) → form_state corrigé → récap.
    assert any("Je relis l'ensemble de la dictée" in t for t in textes)
    attente = next(m for m in conn.sent_json if m["type"] == "awaiting_confirmation")
    assert "Kouassi" in attente["recap"]
    etats = [m for m in conn.sent_json if m["type"] == "form_state"]
    assert etats[-1]["state"]["nom"]["valeur"] == "Kouassi"
    assert types.index("awaiting_confirmation") < types.index("final")
    assert (await results.get(session.id))["formulaire"]["nom"]["valeur"] == "Kouassi"
    snap = metrics.snapshot()["counters"]
    assert snap["corrections_started"] == 1 and snap["fields_corrected"] == 1


async def test_correcteur_en_echec_recap_sans_correction():
    conn, results, session, _ = await _dialogue(CorrecteurFaux([], RuntimeError("GPU")))
    attente = next(m for m in conn.sent_json if m["type"] == "awaiting_confirmation")
    assert "Kwasi" in attente["recap"]
    assert (await results.get(session.id))["statut"] == "termine"


async def test_sans_correcteur_comportement_inchange():
    conn, _, _, metrics = await _dialogue(None)
    textes = [m.get("text", "") for m in conn.sent_json if m["type"] == "transcript"]
    assert not any("Je relis" in t for t in textes)
    assert "corrections_started" not in metrics.snapshot()["counters"]


async def test_resultat_final_porte_la_liste_des_corrections():
    correcteur = CorrecteurFaux([FieldCorrection("nom", "Kwasi", "Kouassi", "dit plus loin")])
    conn, results, session, _ = await _dialogue(correcteur, "Le patient s'appelle Kwasi, pardon Kouassi")
    attente = next(m for m in conn.sent_json if m["type"] == "awaiting_confirmation")
    assert attente["recap"].startswith("J'ai corrigé Nom : Kouassi au lieu de Kwasi.")
    attendu = [{"champ": "nom", "ancienne": "Kwasi", "nouvelle": "Kouassi",
                "type": "contradiction", "raison": "dit plus loin"}]
    assert attente["corrections"] == attendu
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["corrections"] == attendu
    assert (await results.get(session.id))["corrections"] == attendu


async def test_sans_correction_liste_vide_dans_le_final():
    conn, results, session, _ = await _dialogue(None)
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["corrections"] == []
