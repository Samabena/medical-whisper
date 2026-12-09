"""Récapitulatif vocal déterministe + contexte de dialogue (fonctions pures)."""

from __future__ import annotations

from app.application.live.context import build_dialogue_context
from app.application.live.recap import (
    build_clarification_request,
    build_confirmation_reprompt,
    build_correction_ack,
    build_recap,
)
from app.domain.entities import FieldValue, FormDefinition, FormField, FormState
from app.domain.value_objects import Confidence, FieldType, Language


def _form() -> FormDefinition:
    return FormDefinition(
        account_id=1,
        form_id="consult",
        titre="Consultation",
        fields=[
            FormField("nom", "Nom", FieldType.STRING, required=True),
            FormField("age", "Âge", FieldType.INT, required=True),
            FormField("fumeur", "Fumeur", FieldType.BOOL),
            FormField("notes", "Notes", FieldType.TEXT),
        ],
    )


def _state() -> FormState:
    return FormState(
        values={
            "nom": FieldValue("Kouassi", Confidence.CONFIANT),
            "age": FieldValue(42, Confidence.CONFIANT),
            "fumeur": FieldValue(False, Confidence.CONFIANT),
        }
    )


def test_recap_lit_les_champs_remplis_dans_l_ordre_du_formulaire():
    texte = build_recap(_form(), _state(), Language.FR)
    assert "Nom, Kouassi" in texte
    assert "Âge, 42" in texte
    assert "Fumeur, non" in texte  # bool → oui/non (lecture TTS)
    assert "Notes" not in texte  # champ vide : pas lu
    assert texte.index("Nom") < texte.index("Âge") < texte.index("Fumeur")
    assert "?" in texte  # se termine par une demande de confirmation


def test_recap_variantes_deterministes():
    v0 = build_recap(_form(), _state(), Language.FR, variant=0)
    v1 = build_recap(_form(), _state(), Language.FR, variant=1)
    assert v0 != v1  # amorce différente…
    assert build_recap(_form(), _state(), Language.FR, variant=0) == v0  # …mais déterministe
    assert "Kouassi" in v1  # les valeurs sont toujours toutes lues


def test_recap_anglais():
    texte = build_recap(_form(), _state(), Language.EN)
    assert "Fumeur, no" in texte
    assert "?" in texte


def test_correction_ack_ne_relit_que_les_champs_changes():
    changed = {"nom": FieldValue("Dupont", Confidence.CONFIANT)}
    texte = build_correction_ack(changed, _form(), Language.FR)
    assert "Nom, Dupont" in texte
    assert "Âge" not in texte
    assert "?" in texte


def test_clarification_et_relance():
    assert "corriger" in build_clarification_request(Language.FR)
    assert "corrected" in build_clarification_request(Language.EN)
    assert "valider" in build_confirmation_reprompt(Language.FR)


def test_contexte_liste_les_manquants_et_consignes():
    form = _form()
    state = FormState(values={"nom": FieldValue("Kouassi", Confidence.CONFIANT)})
    ctx = build_dialogue_context(form, state, Language.FR)
    assert "Nom : Kouassi" in ctx
    assert "Âge : manquant" in ctx
    assert "Il manque encore : Âge" in ctx  # seuls les requis manquants sont relancés
    assert "Fumeur" in ctx  # l'état liste tous les champs
    assert "ne le récite jamais" in ctx


def test_contexte_complet_interdit_de_conclure():
    ctx = build_dialogue_context(_form(), _state(), Language.FR)
    assert "n'annonce pas la fin toi-même" in ctx
