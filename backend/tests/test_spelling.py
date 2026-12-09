"""LIVE-17.2 — assemblage déterministe des lettres épelées (table de cas)."""

from __future__ import annotations

import pytest

from app.application.live.spelling import assemble_spelling, spell_out
from app.domain.value_objects import Language

CAS_FR = [
    # lettres simples, telles que le STT les écrit
    ("K, O, U, A, S, S, I", "kouassi"),
    ("k o u a s s i", "kouassi"),
    ("K-O-U-A-S-S-I", "kouassi"),
    # noms des lettres
    ("ka, o, u, a, esse, esse, i", "kouassi"),
    ("elle, a, effe, i, thé, té, e", "lafitte"),
    ("zède, a, haine", "zan"),
    ("i grec, a, o", "yao"),
    ("double vé, a, té, t, a, r, a", "wattara"),
    ("ixe, a, vé, i, e, erre", "xavier"),
    ("ache, o, u, ef, o, u, è, t", "houfouèt"),
    # multiplicateurs
    ("K O U A deux S I", "kouassi"),
    ("K O U A double S I", "kouassi"),
    ("K O U A deux fois S I", "kouassi"),
    ("B A 2 L O", "ballo"),
    ("t r o i s trois L", "troislll"),
    # accents
    ("K, E accent aigu, B, E", "kébe"),
    ("D, I, A, B, A, T, E accent aigu", "diabaté"),
    ("A, D, J, A, M, E accent grave", "adjamè"),
    ("B, E circonflexe, T, E", "bête"),
    ("N, O, E tréma, L", "noël"),
    ("F, R, A, N, C cédille, O, I, S", "françois"),
    ("A accent grave", "à"),
    ("é, t, é", "été"),
    # ponctuation
    ("K, O, N, A, N, tiret, B, E, D, I, E", "konan-bedie"),
    ("Y, A, O, trait d'union, K, O, F, F, I", "yao-koffi"),
    ("N, apostrophe, G, U, E, S, S, A, N", "n'guessan"),
    # alphabet de référence
    ("comme Anatole, comme Berthe, comme Anatole", "aba"),
    ("K comme Kilo, O comme Oscar, N comme Nicolas, E", "kone"),
    ("deux comme Louis", "ll"),
    # mots de liaison ignorés
    ("ça s'écrit K, O, N, E", "kone"),
    ("alors, D puis I puis O, P", "diop"),
    ("je vais épeler : T, R, A, O, R, E accent aigu", "traoré"),
]


@pytest.mark.parametrize(("dicte", "attendu"), CAS_FR)
def test_assemblage_fr(dicte, attendu):
    r = assemble_spelling(dicte, Language.FR)
    assert r.word == attendu, (dicte, r)
    assert r.ok


def test_inconnus_signales_sans_inventer():
    r = assemble_spelling("K, O, bidule, N, E", Language.FR)
    assert r.word == "kone" and r.unknown == ["bidule"] and not r.ok
    assert not assemble_spelling("", Language.FR).ok


@pytest.mark.parametrize(("dicte", "attendu"), [
    ("S, M, I, T, H", "smith"),
    ("double L, dash, O", "ll-o"),
    ("M as in Mike, A, R, Y", "mary"),
    ("bee, ar, o, double you", "brow"),
])
def test_assemblage_en(dicte, attendu):
    assert assemble_spelling(dicte, Language.EN).word == attendu


@pytest.mark.parametrize(("mot", "lecture"), [
    ("Kouassi", "K, O, U, A, deux S, I"),
    ("Diabaté", "D, I, A, B, A, T, E accent aigu"),
    ("Konan-Bédié", "K, O, N, A, N, tiret, B, E accent aigu, D, I, E accent aigu"),
    ("N'Guessan", "N, apostrophe, G, U, E, deux S, A, N"),
])
def test_relecture_lettre_par_lettre(mot, lecture):
    assert spell_out(mot, Language.FR) == lecture


@pytest.mark.parametrize("mot", ["kouassi", "diabaté", "konan-bédié", "n'guessan", "françois", "noël"])
def test_aller_retour(mot):
    assert assemble_spelling(spell_out(mot), Language.FR).word == mot
