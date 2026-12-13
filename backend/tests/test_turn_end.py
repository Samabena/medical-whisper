"""VOX-22.2 — Fin de tour sémantique : une phrase inachevée ne déclenche pas de réponse."""

from __future__ import annotations

import asyncio
import time

import pytest

from app.application.live.turn_end import hold_unfinished, is_unfinished, merge_finals
from app.application.ports.stt import SttEndpoint, SttFinal
from app.domain.value_objects import Language
from app.infrastructure.speech.omni import UtteranceFinal

INACHEVEES = [
    "Le patient a…",
    "Le patient a, euh",
    "Il se plaint de",
    "Elle a mal au",
    "Douleur thoracique depuis",
    "Tension à cent quarante sur",
    "Il prend du paracétamol et",
    "Antécédents de diabète, de",
    "Allergique à la",
    "La fièvre est montée à trente-neuf et…",
    "Il tousse depuis trois jours mais",
    "Elle s'appelle Aya, euh,",
    "Le traitement, c'est…",
    "On note une douleur sous",
    "Pas de fièvre, pas de",
    "Le poids est de",
    "Il a été hospitalisé pour",
    "Hum",
    "Le patient est très",
    "Il est né le quinze mars et, heu…",
]

COMPLETES = [
    "Le patient s'appelle Martin.",
    "Il a quarante-cinq ans.",
    "Tension à cent quarante sur quatre-vingt-dix.",
    "Pas d'allergie connue.",
    "Oui.",
    "Non, c'est tout.",
    "Douleur thoracique depuis hier soir.",
    "Elle prend du paracétamol",
    "K, O, U, A, M, É",
    "C'est bon pour moi",
]


@pytest.mark.parametrize("phrase", INACHEVEES)
def test_phrase_inachevee_detectee(phrase):
    assert is_unfinished(phrase, Language.FR)


@pytest.mark.parametrize("phrase", COMPLETES)
def test_phrase_complete_non_retenue(phrase):
    assert not is_unfinished(phrase, Language.FR)


def test_anglais():
    assert is_unfinished("The patient has a history of", Language.EN)
    assert not is_unfinished("The patient is fifty years old.", Language.EN)


def test_fusion_garde_texte_et_audio():
    a = UtteranceFinal("Le patient a…", audio=b"ab")
    b = UtteranceFinal("quarante-cinq ans.", audio=b"cd")
    m = merge_finals(a, b)
    assert m.text == "Le patient a quarante-cinq ans."
    assert m.audio == b"abcd"


async def _source(evts):
    """(délai avant l'événement en s, événement)."""
    for delai, ev in evts:
        await asyncio.sleep(delai)
        yield ev


async def _collecte(evts, hold_s=0.2, active=lambda: True):
    out = []
    t0 = time.perf_counter()
    async for ev in hold_unfinished(_source(evts), hold_s=hold_s, active=active):
        out.append((round(time.perf_counter() - t0, 2), ev))
    return out


async def test_la_suite_est_fusionnee_en_un_seul_tour():
    out = await _collecte([
        (0, SttFinal("Le patient a, euh")),
        (0.05, SttEndpoint()),
        (0.05, SttFinal("quarante-cinq ans.")),
    ])
    finals = [e for _, e in out if isinstance(e, SttFinal)]
    assert [f.text for f in finals] == ["Le patient a quarante-cinq ans."]
    assert any(isinstance(e, SttEndpoint) for _, e in out)  # l'endpoint passe sans délai


async def test_sans_suite_la_phrase_part_a_l_echeance():
    out = await _collecte([(0, SttFinal("Il se plaint de")), (0.6, SttFinal("Oui."))], hold_s=0.2)
    (t1, f1), (_, f2) = out
    assert f1.text == "Il se plaint de" and 0.15 <= t1 < 0.4
    assert f2.text == "Oui."


async def test_phrase_complete_sans_delai():
    out = await _collecte([(0, SttFinal("Il a quarante-cinq ans."))], hold_s=1.0)
    assert out[0][0] < 0.05


async def test_retenue_desactivee_pendant_l_epellation():
    out = await _collecte([(0, SttFinal("K, O,"))], hold_s=1.0, active=lambda: False)
    assert out[0][0] < 0.05


async def test_fin_du_flux_relache_la_phrase_retenue():
    out = await _collecte([(0, SttFinal("Allergique à la"))], hold_s=5.0)
    assert [e.text for _, e in out] == ["Allergique à la"]
