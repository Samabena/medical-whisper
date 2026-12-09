"""Banc d'essai Whisper vs Omni (BENCH-13.1) : transcription, extraction, latences.

Usage (depuis backend/, .env chargé : WHISPERLIVE_URL, LLM_URL, LLM_API_KEY, TTS_*) :

    python -m bench.run --data bench/data --stt whisperlive --passes 5 --out bench/out/whisper.csv
    python -m bench.run --data bench/data --stt omni        --passes 5 --out bench/out/omni.csv
    # transcription seule, sans LLM (en attendant l'instance GPU) :
    python -m bench.run --data bench/data --stt whisperlive --stt-only --passes 5 --out bench/out/whisper_stt.csv

Pour chaque phrase et chaque passage : transcription (WER, termes du lexique retrouvés),
extraction JSON par le LLM auto-hébergé (champs justes, JSON valide), premier token de la
réponse de l'agent et, si un TTS réel est configuré, premier son synthétisé.
Le CSV détaillé est écrit dans `--out`, le résumé est affiché (et ajouté en `.summary.json`).
Le jeu de test (voix réelles) reste HORS GIT : voir bench/README.md.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import time
from pathlib import Path

from app.application.forms.prompt_builder import (
    build_extraction_prompt,
    build_hotwords,
    build_persona,
)
from app.application.ports.llm import LlmError
from app.domain.entities import FormDefinition
from app.infrastructure.config import Settings, get_settings
from app.infrastructure.extraction.json_parse import parse_json_objet
from app.infrastructure.extraction.openai_flat_extractor import build_response_format
from app.infrastructure.llm.factory import build_llm_client
from app.infrastructure.llm.openai_compat import OpenAICompatClient
from app.infrastructure.speech.prompts import cadre_systeme
from bench.dataset import BenchItem, load_form, load_items, read_pcm16_mono_16k
from bench.metrics import field_matches, summarize, term_hits, wer
from bench.transcribers import BenchTranscriber, SttStreamTranscriber, UtteranceTranscriber

CSV_COLS = [
    "config", "passage", "id", "reference", "hypothese", "wer", "terms_found", "terms_total",
    "fields_ok", "fields_total", "json_valid", "stt_ms", "llm_ttft_ms", "tts_first_ms",
    "first_sound_ms",
]


def hotwords_for(form: FormDefinition, settings: Settings) -> list[str]:
    """Mêmes hotwords que le produit : formulaire + lexique global, bornés."""
    from app.infrastructure.stt.lexicon import load_lexicon, merge_hotwords

    mots = build_hotwords(form)
    if settings.stt_lexicon_enabled:
        mots = merge_hotwords(
            mots, load_lexicon(settings.stt_lexicon_dir), settings.stt_hotwords_max_words
        )
    return mots


def build_transcriber(kind: str, form: FormDefinition, settings: Settings,
                      client: OpenAICompatClient, realtime: bool) -> BenchTranscriber:
    if kind == "omni":
        from app.infrastructure.stt.omni_transcriber import OmniTranscriber

        from app.infrastructure.stt.lexicon import load_lexicon

        entries = (
            load_lexicon(settings.stt_lexicon_dir).entries if settings.stt_lexicon_enabled else None
        )
        return UtteranceTranscriber(OmniTranscriber(client), form, entries=entries)
    from app.infrastructure.stt.whisperlive import WhisperLiveStream

    stream = WhisperLiveStream(
        url=settings.whisperlive_url,
        model=settings.whisper_model,
        input_rate=16000,  # le banc fournit déjà du 16 kHz
        initial_prompt=settings.stt_initial_prompt,
    )
    return SttStreamTranscriber(stream, realtime=realtime)


async def extract_raw(client: OpenAICompatClient, form: FormDefinition, texte: str
                      ) -> tuple[dict, bool]:
    """Extraction comme le produit, mais en gardant la validité du JSON (critère de bascule)."""
    try:
        contenu = await client.chat(
            [{"role": "system", "content": build_extraction_prompt(form)},
             {"role": "user", "content": texte}],
            temperature=0.0,
            response_format=build_response_format(form),
        )
        data = parse_json_objet(contenu)
    except (LlmError, ValueError):
        return {}, False
    if not isinstance(data, dict):
        return {}, False
    return {k: v for k, v in data.items() if v is not None}, True


async def agent_ttft(client: OpenAICompatClient, form: FormDefinition, texte: str,
                     settings: Settings) -> tuple[float | None, str]:
    """Délai du premier token de la réponse de l'agent, et sa première phrase (pour le TTS)."""
    langue = form.langue
    messages = [{"role": "system", "content": cadre_systeme(build_persona(form), langue)},
                {"role": "user", "content": texte}]
    debut = time.perf_counter()
    ttft: float | None = None
    morceaux: list[str] = []
    try:
        async for bout in client.stream_chat(messages, max_tokens=settings.agent_max_tokens):
            if ttft is None:
                ttft = (time.perf_counter() - debut) * 1000
            morceaux.append(bout)
            if any(p in bout for p in ".?!"):
                break  # la première phrase suffit pour mesurer le premier son
    except LlmError:
        return None, ""
    return ttft, "".join(morceaux).strip()


async def tts_first_chunk(settings: Settings, phrase: str) -> float | None:
    if settings.tts_backend == "stub" or not phrase:
        return None
    from app.infrastructure.tts.factory import build_tts

    tts = build_tts(settings)
    debut = time.perf_counter()
    async for pcm in tts.stream(phrase, settings.tts_voice_path):
        if pcm:
            return (time.perf_counter() - debut) * 1000
    return None


async def run_item(item: BenchItem, passage: int, transcriber: BenchTranscriber,
                   form: FormDefinition, hotwords: list[str], client: OpenAICompatClient,
                   settings: Settings, with_agent: bool, with_extract: bool = True) -> dict:
    pcm = read_pcm16_mono_16k(item.audio)
    hyp, stt_ms = await transcriber.transcribe(pcm, hotwords)
    trouves, total = term_hits(item.termes, hyp)
    json_ok: bool | None = None
    ok = n = 0
    if with_extract:
        champs, json_ok = await extract_raw(client, form, hyp) if hyp else ({}, False)
        ok, n = field_matches(item.champs, champs)
    ttft, phrase = (await agent_ttft(client, form, hyp, settings)) if with_agent and hyp else (None, "")
    tts_ms = await tts_first_chunk(settings, phrase) if with_agent else None
    premier = stt_ms + ttft + (tts_ms or 0.0) if ttft is not None else None
    return {
        "config": transcriber.name, "passage": passage, "id": item.id,
        "reference": item.transcript, "hypothese": hyp, "wer": round(wer(item.transcript, hyp), 4),
        "terms_found": trouves, "terms_total": total, "fields_ok": ok, "fields_total": n,
        "json_valid": json_ok, "stt_ms": round(stt_ms, 1),
        "llm_ttft_ms": None if ttft is None else round(ttft, 1),
        "tts_first_ms": None if tts_ms is None else round(tts_ms, 1),
        "first_sound_ms": None if premier is None else round(premier, 1),
    }


async def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--data", type=Path, required=True, help="dossier du jeu de test")
    p.add_argument("--stt", choices=["whisperlive", "omni"], required=True)
    p.add_argument("--passes", type=int, default=5, help="au moins 5 (un passage ne prouve rien)")
    p.add_argument("--out", type=Path, required=True, help="CSV détaillé")
    p.add_argument("--no-agent", action="store_true", help="ne pas mesurer la réponse ni le TTS")
    p.add_argument("--realtime", action="store_true", help="WhisperLive : audio au rythme réel")
    p.add_argument("--stt-only", action="store_true",
                   help="transcription seule (WER, termes, délai STT) : aucun appel au LLM")
    args = p.parse_args(argv)
    if args.stt_only and args.stt == "omni":
        p.error("--stt-only n'a pas de sens avec --stt omni (Omni transcrit via le LLM)")
    with_agent = not (args.no_agent or args.stt_only)

    settings = get_settings()
    form = load_form(args.data / "form.json")
    items = load_items(args.data)
    client = build_llm_client(settings)
    transcriber = build_transcriber(args.stt, form, settings, client, args.realtime)
    hotwords = hotwords_for(form, settings)

    rows: list[dict] = []
    try:
        for passage in range(1, args.passes + 1):
            for item in items:
                row = await run_item(item, passage, transcriber, form, hotwords, client,
                                     settings, with_agent, with_extract=not args.stt_only)
                rows.append(row)
                champs = "" if args.stt_only else f" champs={row['fields_ok']}/{row['fields_total']}"
                print(f"[{passage}/{args.passes}] {item.id} WER={row['wer']:.2f} "
                      f"termes={row['terms_found']}/{row['terms_total']}{champs}")
    finally:
        await client.aclose()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLS)
        w.writeheader()
        w.writerows(rows)
    resume = {"config": transcriber.name, "passes": args.passes, **summarize(rows)}
    if args.stt_only:  # pas d'extraction : ces taux n'ont pas été mesurés
        resume.update(champs_justes=None, json_valide=None, stt_only=True)
    args.out.with_suffix(".summary.json").write_text(
        json.dumps(resume, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(resume, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
