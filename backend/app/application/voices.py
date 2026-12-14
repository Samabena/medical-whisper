"""Catalogue des voix publiques (API-24.1).

Une plateforme choisit une voix par un identifiant STABLE (« awa »). Le serveur relie cet
identifiant au moteur de synthèse du moment (`tts`) : quand la voix ivoirienne enregistrée
remplacera la voix provisoire, les plateformes en profiteront sans changer leur code.
`tts` vide = voix par défaut du moteur (ou celle du compte).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Voice:
    id: str
    label: str
    langue: str
    genre: str = ""
    description: str = ""
    statut: str = "disponible"  # « disponible » ou « provisoire »
    tts: str = ""  # interne : voix du moteur de synthèse, jamais exposée

    def public(self) -> dict:
        return {
            "id": self.id, "label": self.label, "langue": self.langue, "genre": self.genre,
            "description": self.description, "statut": self.statut,
        }


class VoiceCatalog:
    def __init__(self, voices: dict[str, dict], default: str) -> None:
        self._voices = {vid: Voice(id=vid, **{k: str(v) for k, v in spec.items()}) for vid, spec in voices.items()}
        if default not in self._voices:
            raise ValueError(f"Voix par défaut {default!r} absente du catalogue.")
        self.default = default

    def get(self, voice_id: str | None) -> Voice | None:
        return self._voices.get(voice_id or "")

    def __contains__(self, voice_id: object) -> bool:
        return voice_id in self._voices

    def public(self) -> list[dict]:
        return [v.public() for v in self._voices.values()]
