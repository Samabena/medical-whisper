"""Jeu de test du banc d'essai (BENCH-13.1).

Dossier (HORS GIT : voix réelles) :
    form.json        formulaire : {"form_id", "titre", "langue", "fields": [{name, label, type,
                     required?, enum_values?, description?}]}
    manifest.jsonl   une phrase par ligne : {"id", "audio": "p01.wav", "transcript": "...",
                     "champs": {nom: valeur|null}, "termes": ["Kouassi", "amoxicilline"]}
    *.wav            16 kHz mono 16 bits
"""

from __future__ import annotations

import json
import wave
from dataclasses import dataclass, field
from pathlib import Path

from app.domain.entities import FormDefinition, FormField
from app.domain.value_objects import FieldType, Language


@dataclass(frozen=True)
class BenchItem:
    id: str
    audio: Path
    transcript: str
    champs: dict[str, object] = field(default_factory=dict)
    termes: list[str] = field(default_factory=list)


def load_form(path: Path) -> FormDefinition:
    data = json.loads(path.read_text(encoding="utf-8"))
    return FormDefinition(
        account_id=0,
        form_id=data.get("form_id", "bench"),
        titre=data.get("titre", "Banc d'essai"),
        langue=Language(data["langue"]) if data.get("langue") else Language.FR,
        fields=[
            FormField(
                name=f["name"],
                label=f.get("label", f["name"]),
                type=FieldType(f.get("type", "string")),
                required=bool(f.get("required", False)),
                enum_values=list(f.get("enum_values", [])),
                description=f.get("description", ""),
            )
            for f in data["fields"]
        ],
    )


def load_items(directory: Path) -> list[BenchItem]:
    items: list[BenchItem] = []
    for ligne in (directory / "manifest.jsonl").read_text(encoding="utf-8").splitlines():
        if not ligne.strip():
            continue
        d = json.loads(ligne)
        items.append(
            BenchItem(
                id=str(d["id"]),
                audio=directory / d["audio"],
                transcript=d.get("transcript", ""),
                champs=dict(d.get("champs", {})),
                termes=list(d.get("termes", [])),
            )
        )
    return items


def read_pcm16_mono_16k(path: Path) -> bytes:
    """PCM brut d'un WAV 16 kHz mono 16 bits (refuse tout autre format, sans rééchantillonner)."""
    with wave.open(str(path), "rb") as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
            raise ValueError(
                f"{path.name} : attendu 16 kHz mono 16 bits "
                f"(ffmpeg -i in -ar 16000 -ac 1 -sample_fmt s16 out.wav)"
            )
        return w.readframes(w.getnframes())
