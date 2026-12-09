"""LEX-18.3 — le jeu d'évaluation ne sert jamais à régler les consignes (contrôle par empreintes)."""

from __future__ import annotations

import json
from pathlib import Path

from app.application.forms.prompt_builder import (
    build_correction_prompt,
    build_extraction_prompt,
    build_persona,
    build_spelling_transcription_prompt,
    build_transcription_prompt,
)
from app.domain.entities import FormDefinition, FormField
from app.domain.value_objects import FieldType, Language
from bench.heldout import fingerprints_of, leaks, load_fingerprints, register, shingles

BACKEND = Path(__file__).resolve().parents[1]


def _formulaires() -> list[FormDefinition]:
    consult = FormDefinition(account_id=0, form_id="consult", titre="Consultation", fields=[
        FormField("nom", "Nom du patient", FieldType.STRING, required=True),
        FormField("age", "Âge", FieldType.INT),
        FormField("diagnostic", "Diagnostic", FieldType.STRING),
        FormField("traitement", "Traitement prescrit", FieldType.TEXT),
        FormField("sexe", "Sexe", FieldType.ENUM, enum_values=["masculin", "féminin"]),
    ])
    formulaires = [consult]
    bench_form = BACKEND / "bench" / "data" / "heldout" / "form.json"
    if bench_form.exists():  # le formulaire du banc, s'il est présent sur ce poste
        from bench.dataset import load_form

        formulaires.append(load_form(bench_form))
    return formulaires


def guarded_texts() -> list[str]:
    """Tout ce qui finit dans une consigne : consignes générées + texte source de `app/`."""
    from app.infrastructure.stt.lexicon import load_lexicon

    textes: list[str] = []
    entries = load_lexicon().entries
    for form in _formulaires():
        textes += [
            build_extraction_prompt(form), build_correction_prompt(form), build_persona(form),
            build_transcription_prompt(form, entries=entries),
        ]
    textes += [build_spelling_transcription_prompt(lang) for lang in Language]
    for chemin in sorted((BACKEND / "app").rglob("*")):
        if chemin.suffix in (".py", ".txt", ".json", ".md") and chemin.is_file():
            textes.append(chemin.read_text(encoding="utf-8", errors="ignore"))
    return textes


def test_aucune_consigne_ne_reprend_le_jeu_d_evaluation():
    fuites = leaks(guarded_texts())
    assert not fuites, f"Phrases du jeu d'évaluation reprises dans une consigne : {fuites[:5]}"


def test_le_controle_detecte_une_fuite(tmp_path):
    phrase = "Le patient Kouassi Yao a reçu de l'amoxicilline mille milligrammes hier soir"
    registre = fingerprints_of([phrase])
    exemple_few_shot = f"Exemple : « {phrase} » → {{\"nom\": \"Kouassi Yao\"}}"
    assert leaks([exemple_few_shot], registre)  # recopiée dans un exemple : détectée
    assert not leaks(["Le patient Konan a reçu du paracétamol"], registre)  # autre phrase : libre
    # Les termes isolés du lexique (Kouassi, amoxicilline) restent autorisés.
    assert not leaks(["Kouassi, Yao, amoxicilline, milligrammes"], registre)


def test_registre_sans_texte_en_clair(tmp_path):
    data = tmp_path / "heldout"
    data.mkdir()
    (data / "manifest.jsonl").write_text(json.dumps({
        "id": "p01", "audio": "p01.wav",
        "transcript": "Madame Bamba Awa quarante deux ans fièvre depuis trois jours",
    }) + "\n", encoding="utf-8")
    sortie = tmp_path / "empreintes.txt"
    n = register(data, sortie)
    contenu = sortie.read_text(encoding="utf-8")
    assert n == len(shingles("Madame Bamba Awa quarante deux ans fièvre depuis trois jours"))
    assert "bamba" not in contenu.lower() and "fièvre" not in contenu
    assert len(load_fingerprints(sortie)) == n
