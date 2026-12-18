"""Test micro du 2026-12-18 : Omni « transcrit » alors que personne ne parle."""

from __future__ import annotations

from app.application.forms.prompt_builder import build_transcription_instruction, mostly_terms
from app.domain.value_objects import Language
from app.infrastructure.speech.omni import plausible

TERMES = ["Kouassi", "Daouda", "paludisme", "faible", "moyen", "élevé", "Motif de consultation"]


def test_termes_de_la_liste_melanges_sont_une_recitation():
    # Rendu tel quel par Omni sur du silence : termes mélangés et nombres inventés.
    assert mostly_terms("Kouassi, 25, paludisme, 2024-07-15, élevé, Daouda", TERMES)


def test_vraie_phrase_avec_un_terme_n_est_pas_une_recitation():
    assert not mostly_terms("Le patient Kouassi a de la fièvre depuis trois jours", TERMES)
    assert not mostly_terms("Kouassi", TERMES)  # un nom seul est une vraie réponse


def test_paragraphe_dans_une_seconde_d_audio_est_une_invention():
    invente = (
        "C'est un patient de sexe masculin, âgé de 35 ans, qui consulte pour une fièvre "
        "de 4 jours d'évolution, associée à des maux de tête et des courbatures."
    )
    assert not plausible(invente, 1.2)
    assert plausible(invente, 8.0)  # dit en 8 s : possible
    assert plausible("Bonjour.", 0.4)


def test_consigne_demande_un_texte_vide_sans_parole():
    assert "rends un texte vide" in build_transcription_instruction(Language.FR, [])
    assert "return empty text" in build_transcription_instruction(Language.EN, [])
