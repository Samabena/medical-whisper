"""Détection d'intention de validation vocale (phase récapitulatif)."""

from __future__ import annotations

import pytest

from app.application.live.confirmation import detect_intent
from app.domain.value_objects import Language


@pytest.mark.parametrize(
    "texte",
    [
        "oui",
        "Oui c'est bon",
        "c'est correct",
        "parfait",
        "je confirme",
        "tu peux valider",
        "OK nickel",
        "termine",
        "tout est bon merci",
    ],
)
def test_confirmations_francaises(texte):
    assert detect_intent(texte, Language.FR) == "confirme"


@pytest.mark.parametrize(
    "texte",
    [
        "non",
        "non c'est faux",
        "il y a une erreur",
        "attends",
        "corrige le nom",
        "change la date",
        "c'est pas bon",
    ],
)
def test_infirmations_francaises(texte):
    assert detect_intent(texte, Language.FR) == "infirme"


def test_l_infirmation_prime_sur_la_confirmation():
    # « oui mais » = l'utilisateur veut corriger : jamais une validation.
    assert detect_intent("oui mais il y a une erreur", Language.FR) == "infirme"
    assert detect_intent("oui, corrige le nom d'abord", Language.FR) == "infirme"


@pytest.mark.parametrize("texte", ["euh", "le patient tousse", "je réfléchis", ""])
def test_texte_neutre_donne_autre(texte):
    assert detect_intent(texte, Language.FR) == "autre"


@pytest.mark.parametrize(
    "texte,attendu",
    [
        ("yes", "confirme"),
        ("that's right", "confirme"),
        ("all good", "confirme"),
        ("confirmed, we're done", "confirme"),
        ("no", "infirme"),
        ("that's wrong", "infirme"),
        ("wait, change the name", "infirme"),
        ("hmm let me think", "autre"),
    ],
)
def test_intentions_anglaises(texte, attendu):
    assert detect_intent(texte, Language.EN) == attendu


def test_apostrophe_typographique_normalisee():
    assert detect_intent("c’est bon", Language.FR) == "confirme"
