"""LEX-18.1 — lexique structuré par domaine ; la consigne reste sous le budget quelle que soit sa taille."""

from __future__ import annotations

import pytest

from app.application.forms.prompt_builder import (
    build_transcription_prompt,
    estimate_tokens,
    relevant_domains,
    select_lexicon_terms,
)
from app.domain.entities import FormDefinition, FormField
from app.domain.value_objects import LEXICON_DOMAINS, FieldType, LexiconEntry
from app.infrastructure.stt.lexicon import load_lexicon, parse_lexicon_file


def _form(*champs):
    return FormDefinition(account_id=1, form_id="f", titre="F", fields=list(champs))


CONSULT = _form(
    FormField("nom", "Nom du patient", FieldType.STRING),
    FormField("diagnostic", "Diagnostic", FieldType.STRING),
    FormField("traitement", "Traitement prescrit", FieldType.TEXT),
)
CONSTANTES = _form(
    FormField("poids", "Poids", FieldType.NUMBER), FormField("age", "Âge", FieldType.INT),
)


def test_parse_directives_attributs_et_type_commercial():
    texte = """# commentaire
# @domaine: medicaments
# @type: dci
# @source: LNME
amoxicilline
Augmentin | dci=amoxicilline-acide clavulanique
Doliprane | type=dci
"""
    a, b, c = parse_lexicon_file(texte)
    assert a == LexiconEntry("amoxicilline", "medicaments", "dci", "LNME")
    assert b.type == "commercial" and b.expansion == "amoxicilline-acide clavulanique"
    assert c.type == "dci"  # type explicite prioritaire sur la majuscule


def test_lexicon_du_package_structure_et_trace():
    lex = load_lexicon()
    domaines = {e.domain for e in lex.entries}
    assert domaines == set(LEXICON_DOMAINS)
    assert all(e.source and e.type for e in lex.entries)  # source et type pour chaque terme
    assert {"prenom", "nom_famille"} <= {e.type for e in lex.by_domain("noms")}
    assert {"dci", "commercial"} <= {e.type for e in lex.by_domain("medicaments")}
    assert all(e.code for e in lex.by_domain("cim10"))
    assert all(e.expansion for e in lex.by_domain("abreviations"))
    # compatibilité hotwords Whisper : catégories en termes simples, sans attributs
    assert lex.medicaments and not any("|" in t for t in lex.medicaments)


def test_domaines_du_formulaire():
    assert relevant_domains(CONSULT) == ["noms", "cim10", "pathologies", "abreviations", "medicaments"]
    assert relevant_domains(CONSTANTES) == []


def test_seuls_les_domaines_du_formulaire_sont_injectes():
    lex = load_lexicon()
    termes = select_lexicon_terms(CONSTANTES, lex.entries, budget_tokens=10_000)
    assert termes == ["Poids", "Âge"]  # aucun nom, médicament ni diagnostic
    termes = set(select_lexicon_terms(CONSULT, lex.entries, budget_tokens=10_000))
    assert "Kouassi" in termes and "paludisme" in termes and "Coartem" in termes
    assert "TDR paludisme" not in termes  # domaine « actes » non concerné


@pytest.mark.parametrize("taille", [0, 100, 10_000, 200_000])
@pytest.mark.parametrize("budget", [120, 400, 750])
def test_consigne_sous_le_budget_quelle_que_soit_la_taille(taille, budget):
    entries = [
        LexiconEntry(f"terme{i}-{d}", d, "x", "test") for i in range(taille // 4)
        for d in ("noms", "medicaments", "cim10", "pathologies")
    ]
    consigne = build_transcription_prompt(CONSULT, entries=entries, budget_tokens=budget)
    assert estimate_tokens(consigne) <= budget
    if taille and budget >= 400:
        assert "terme0-noms" in consigne  # les domaines du formulaire sont bien servis


def test_tour_de_role_entre_domaines():
    entries = [LexiconEntry(f"n{i}", "noms") for i in range(50)] + [
        LexiconEntry(f"m{i}", "medicaments") for i in range(50)
    ]
    form = _form(FormField("nom", "Nom", FieldType.STRING),
                 FormField("traitement", "Traitement", FieldType.STRING))
    termes = select_lexicon_terms(form, entries, budget_tokens=20)
    assert termes[:2] == ["Nom", "Traitement"]
    assert any(t.startswith("n") for t in termes[2:]) and any(t.startswith("m") for t in termes[2:])
