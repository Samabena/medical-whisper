"""BENCH-13.1 — banc d'essai : métriques, jeu de test, transcripteurs, ligne de mesure."""

from __future__ import annotations

import base64
import io
import json
import wave
from pathlib import Path

import httpx
import pytest

from app.application.forms.prompt_builder import build_transcription_prompt
from app.domain.entities import FormDefinition, FormField
from app.domain.value_objects import FieldType, Language
from app.infrastructure.config import Settings
from app.infrastructure.llm.openai_compat import OpenAICompatClient
from app.infrastructure.stt.omni_transcriber import OmniTranscriber, pcm16_to_wav
from app.infrastructure.stt.stub import StubSttStream
from bench.dataset import load_form, load_items, read_pcm16_mono_16k
from bench.metrics import (
    field_matches,
    nombre_en_lettres,
    normalize,
    summarize,
    term_hits,
    wer,
)
from bench.run import run_item
from bench.transcribers import SttStreamTranscriber, UtteranceTranscriber


# --- Métriques ----------------------------------------------------------------
def test_wer():
    assert wer("le patient a de la fièvre", "le patient a de la fièvre") == 0.0
    assert wer("le patient a de la fièvre", "Le patient a la fièvre.") == pytest.approx(1 / 6)
    assert wer("", "") == 0.0 and wer("", "bruit") == 1.0


@pytest.mark.parametrize("n, lettres", [
    (0, "zéro"), (16, "seize"), (17, "dix sept"), (21, "vingt et un"), (71, "soixante et onze"),
    (72, "soixante douze"), (80, "quatre vingt"), (81, "quatre vingt un"),
    (91, "quatre vingt onze"), (100, "cent"), (200, "deux cent"), (138, "cent trente huit"),
    (1000, "mille"), (2026, "deux mille vingt six"), (62400, "soixante deux mille quatre cent"),
])
def test_nombre_en_lettres(n, lettres):
    assert nombre_en_lettres(n) == lettres


def test_wer_compare_les_nombres_en_lettres():
    ref = "Monsieur Traoré, soixante-trois ans, tension seize dix, quatre-vingts kilos."
    assert wer(ref, "Monsieur Traoré, 63 ans, tension 16-10, 80 kilos.") == 0.0
    assert wer("Consultation du douze décembre deux mille vingt-six.",
               "Consultation du 12 décembre 2026") == 0.0
    # une vraie erreur de nombre reste comptée
    assert wer("tension à treize huit", "tension à 138") > 0


def test_normalize_et_termes_sans_accents():
    assert normalize("Amoxicilline, 500 mg !") == "amoxicilline 500 mg"
    assert term_hits(["Kouassi", "amoxicilline", "Bété"], "kouassi prend de l'amoxicilline. bete") == (3, 3)
    assert term_hits(["Yao"], "Yaoundé") == (0, 1)  # mot entier seulement


def test_field_matches():
    attendus = {"nom": "Kouassi", "age": 45, "allergie": None}
    assert field_matches(attendus, {"nom": "kouassi", "age": 45.0}) == (3, 3)
    assert field_matches(attendus, {"nom": "Konan", "allergie": "pénicilline"}) == (0, 3)


def test_summarize():
    rows = [
        {"wer": 0.1, "terms_found": 1, "terms_total": 2, "fields_ok": 2, "fields_total": 2,
         "json_valid": True, "stt_ms": 100, "llm_ttft_ms": 200, "first_sound_ms": 400},
        {"wer": 0.3, "terms_found": 1, "terms_total": 2, "fields_ok": 1, "fields_total": 2,
         "json_valid": False, "stt_ms": 300, "llm_ttft_ms": None, "first_sound_ms": None},
    ]
    s = summarize(rows)
    assert s["wer_moyen"] == pytest.approx(0.2)
    assert s["termes_reconnus"] == 0.5 and s["champs_justes"] == 0.75
    assert s["json_valide"] == 0.5 and s["stt_ms_median"] == 200 and s["premier_son_ms_median"] == 400


# --- Jeu de test --------------------------------------------------------------
def _wav(path: Path, rate: int = 16000, n: int = 1600) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x01" * n)


@pytest.fixture
def jeu(tmp_path: Path) -> Path:
    (tmp_path / "form.json").write_text(json.dumps({
        "form_id": "consultation", "titre": "Consultation", "langue": "fr",
        "fields": [{"name": "nom", "label": "Nom", "type": "string", "required": True},
                   {"name": "age", "label": "Âge", "type": "int"}],
    }), encoding="utf-8")
    (tmp_path / "manifest.jsonl").write_text(json.dumps({
        "id": "p01", "audio": "p01.wav", "transcript": "Le patient Kouassi a 45 ans",
        "champs": {"nom": "Kouassi", "age": 45}, "termes": ["Kouassi"],
    }) + "\n", encoding="utf-8")
    _wav(tmp_path / "p01.wav")
    return tmp_path


def test_chargement_du_jeu(jeu: Path):
    form = load_form(jeu / "form.json")
    assert [f.name for f in form.fields] == ["nom", "age"] and form.langue is Language.FR
    (item,) = load_items(jeu)
    assert item.champs == {"nom": "Kouassi", "age": 45}
    assert len(read_pcm16_mono_16k(item.audio)) == 3200


def test_wav_hors_format_refuse(tmp_path: Path):
    _wav(tmp_path / "x.wav", rate=24000)
    with pytest.raises(ValueError):
        read_pcm16_mono_16k(tmp_path / "x.wav")


# --- Transcripteurs -----------------------------------------------------------
def _form() -> FormDefinition:
    return FormDefinition(account_id=0, form_id="f", titre="F", langue=Language.FR,
                          fields=[FormField("nom", "Nom", FieldType.STRING)])


async def test_stt_stream_transcriber_transmet_hotwords_et_rend_le_final():
    stream = StubSttStream(utterances=["Le patient Kouassi a 45 ans"])
    t = SttStreamTranscriber(stream, timeout_s=1)
    texte, ms = await t.transcribe(b"\x00" * 8000, ["Kouassi"])
    assert texte == "Le patient Kouassi a 45 ans" and ms >= 0
    assert stream.last_hotwords == ["Kouassi"]


def test_consigne_de_transcription_inclut_le_lexique():
    c = build_transcription_prompt(_form(), ["Kouassi", "amoxicilline"])
    assert "mot pour mot" in c and "Kouassi, amoxicilline" in c
    assert "Nom" in build_transcription_prompt(_form())  # défaut : termes du formulaire


async def test_omni_transcriber_envoie_wav_base64_et_consigne():
    vu: dict = {}

    def handler(req: httpx.Request) -> httpx.Response:
        vu["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": " Kouassi\n45 ans "}}]})

    client = OpenAICompatClient("http://gpu/v1", transport=httpx.MockTransport(handler))
    pcm = b"\x01\x00" * 160
    texte = await OmniTranscriber(client).transcribe(pcm, prompt="Transcris.")
    assert texte == "Kouassi 45 ans"
    contenu = vu["body"]["messages"][0]["content"]
    assert contenu[0] == {"type": "text", "text": "Transcris."}
    audio = contenu[1]["input_audio"]
    assert audio["format"] == "wav"
    wav = base64.b64decode(audio["data"])
    assert wav == pcm16_to_wav(pcm)
    with wave.open(io.BytesIO(wav)) as w:
        assert (w.getframerate(), w.getnchannels()) == (16000, 1)
    assert vu["body"]["temperature"] == 0.0


async def test_omni_transcriber_audio_vide_sans_appel():
    def interdit(req):
        raise AssertionError

    client = OpenAICompatClient("http://gpu/v1", transport=httpx.MockTransport(interdit))
    assert await OmniTranscriber(client).transcribe(b"", prompt="x") == ""


# --- Ligne de mesure complète (GPU simulé) ------------------------------------
async def test_run_item_mesure_transcription_extraction_et_agent(jeu: Path):
    def gpu(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        if body.get("stream"):
            sse = 'data: {"choices":[{"delta":{"content":"Merci."}}]}\n\ndata: [DONE]\n\n'
            return httpx.Response(200, content=sse.encode())
        if "response_format" in body:
            return httpx.Response(200, json={"choices": [{"message": {
                "content": '{"nom": "Kouassi", "age": 45}'}}]})
        return httpx.Response(200, json={"choices": [{"message": {
            "content": "Le patient Kouassi a 45 ans"}}]})

    client = OpenAICompatClient("http://gpu/v1", transport=httpx.MockTransport(gpu))
    form = load_form(jeu / "form.json")
    (item,) = load_items(jeu)
    settings = Settings(_env_file=None, jwt_secret="x" * 32, admin_password="y")
    row = await run_item(item, 1, UtteranceTranscriber(OmniTranscriber(client), form), form,
                         ["Kouassi"], client, settings, with_agent=True)
    assert row["config"] == "omni" and row["wer"] == 0.0
    assert (row["terms_found"], row["fields_ok"], row["json_valid"]) == (1, 2, True)
    assert row["llm_ttft_ms"] is not None and row["first_sound_ms"] is not None
    assert row["tts_first_ms"] is None  # TTS stub : pas de mesure du premier son synthétisé


async def test_run_item_stt_seul_n_appelle_jamais_le_llm(jeu: Path):
    def interdit(req):
        raise AssertionError("aucun appel LLM attendu en --stt-only")

    client = OpenAICompatClient("http://gpu/v1", transport=httpx.MockTransport(interdit))
    form = load_form(jeu / "form.json")
    (item,) = load_items(jeu)
    settings = Settings(_env_file=None, jwt_secret="x" * 32, admin_password="y")
    stream = StubSttStream(utterances=["Le patient Kouassi a 45 ans"])
    row = await run_item(item, 1, SttStreamTranscriber(stream, timeout_s=1), form,
                         ["Kouassi"], client, settings, with_agent=False, with_extract=False)
    assert row["wer"] == 0.0 and row["terms_found"] == 1
    assert (row["fields_ok"], row["fields_total"], row["json_valid"]) == (0, 0, None)
    assert row["llm_ttft_ms"] is None
