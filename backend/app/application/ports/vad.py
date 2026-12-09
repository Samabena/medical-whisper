"""Port de détection de parole (VOX-14.2) — remplace l'endpointing de WhisperLive.

Avec Qwen3-Omni, plus de STT en streaming : c'est le VAD du backend qui découpe le flux
micro en phrases. On pousse du PCM s16le 16 kHz mono et on reçoit des événements :

- `SpeechStart`   : début de parole confirmé (au moins `min_speech_ms` de voix : une toux
  ou un « hmm » trop court n'en produit pas) ;
- `ShortSilence`  : pause courte en cours de phrase — sert au déclenchement spéculatif ;
  porte l'audio de la phrase jusque-là ;
- `SpeechResumed` : la parole reprend après une `ShortSilence` (spéculation à annuler) ;
- `SpeechEnd`     : fin de phrase (silence ≥ `silence_ms`, fin forcée ou durée max) ;
  porte l'audio complet de la phrase, prêt à être transcrit.

Aucune dépendance réseau ni modèle ici : l'adapter (Silero ONNX) vit en infrastructure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class SpeechStart:
    """Début de parole confirmé."""


@dataclass(frozen=True)
class ShortSilence:
    """Pause courte : la phrase est peut-être finie. `audio` = PCM 16 kHz de la phrase."""

    audio: bytes


@dataclass(frozen=True)
class SpeechResumed:
    """La parole reprend après une pause courte."""


@dataclass(frozen=True)
class SpeechEnd:
    """Fin de phrase. `audio` = PCM s16le 16 kHz mono de la phrase entière."""

    audio: bytes


VadEvent = SpeechStart | ShortSilence | SpeechResumed | SpeechEnd


@runtime_checkable
class VadSession(Protocol):
    """Détection de parole sur un flux micro (une instance par session live)."""

    def process(self, pcm16k: bytes) -> list[VadEvent]:
        """Analyse une trame PCM s16le 16 kHz mono (taille quelconque)."""
        ...

    def flush(self) -> list[VadEvent]:
        """Fin de tour explicite : clôt la phrase en cours (`SpeechEnd`) s'il y en a une."""
        ...

    def set_silence_ms(self, ms: int) -> None:
        """Change à chaud le silence de fin de phrase (épellation : ≈ 1,5 s)."""
        ...


@runtime_checkable
class VadPort(Protocol):
    """Fabrique de sessions de détection de parole."""

    def open(self) -> VadSession: ...
