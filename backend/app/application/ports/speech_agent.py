"""Port de l'agent vocal full-duplex (MODEL-6.1).

Abstraction de l'agent vocal (sandwich STT+agent+TTS en prod, stub en dev). Les cas
d'usage `live` dépendent de cette interface, jamais de l'implémentation concrète (DIP).

Contrat full-duplex : on **envoie** des trames audio utilisateur en continu et on
**reçoit** un flux d'événements (audio de l'agent, transcripts, fin de tour) — les deux
sens étant concurrents. Aucune dépendance à FastAPI, SQLAlchemy ou au réseau ici.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import AsyncIterator, Literal, Protocol, runtime_checkable

from app.domain.value_objects import Language

# Format audio d'échange (24 kHz mono capté par le front). L'adapter gère le codec réel
# et le rééchantillonnage vers le STT ; le port raisonne en trames d'octets.
SAMPLE_RATE = 24_000
CHANNELS = 1

Speaker = Literal["user", "agent"]


@dataclass(frozen=True)
class AudioChunk:
    """Audio produit par l'agent, à rejouer au client (PCM/Opus 24 kHz)."""

    data: bytes


@dataclass(frozen=True)
class Transcript:
    """Texte reconnu (user) ou généré (agent). Alimente l'extracteur (EPIC 8).

    `stable` marque un partiel jugé fiable (confiance ≥ seuil) sur lequel le
    déclenchement **spéculatif** peut agir sans attendre le final (LIVE-7.4).
    """

    text: str
    speaker: Speaker
    is_final: bool = False
    stable: bool = False
    # Transcription utilisateur suspecte : les valeurs qu'elle apporte restent « incertain ».
    doubtful: bool = False


@dataclass(frozen=True)
class SpeechEndpoint:
    """Fin de parole utilisateur détectée (VAD endpointing).

    Émis **avant** le transcript final validé : permet à l'orchestrateur de lancer
    l'agent en spéculatif sur le meilleur partiel stable (gain ~1–2 s). Cf. ARCHITECTURE §5.
    """


@dataclass(frozen=True)
class Backchannel:
    """Court accusé de réception (« d'accord… ») à jouer immédiatement (LIVE-7.4).

    Masque la latence de réflexion de l'agent. `audio` est optionnel : si absent,
    le client peut se contenter de `text`.
    """

    text: str
    audio: bytes | None = None


@dataclass(frozen=True)
class AgentTurnEnd:
    """L'agent a fini de parler — le client peut reprendre la parole."""


# Code d'erreur : le LLM (GPU) ne répond plus. L'orchestrateur prévient l'utilisateur par un
# message parlé et clôt la session en « incomplet » au lieu de couper net (LIVE-12.5).
LLM_UNAVAILABLE = "llm_unavailable"


@dataclass(frozen=True)
class SpeechError:
    """Erreur côté modèle. `code` qualifie les erreurs gérées (ex. `LLM_UNAVAILABLE`)."""

    message: str
    code: str = ""


# Événements émis par le modèle vers le client.
SpeechEvent = (
    AudioChunk | Transcript | SpeechEndpoint | Backchannel | AgentTurnEnd | SpeechError
)


@runtime_checkable
class SpeechSession(Protocol):
    """Session de dialogue ouverte avec le modèle (full-duplex)."""

    async def send_audio(self, frame: bytes) -> None:
        """Envoie une trame audio utilisateur au modèle."""
        ...

    async def end_user_turn(self) -> None:
        """Signale que l'utilisateur a fini de parler (aide au turn-taking)."""
        ...

    def events(self) -> AsyncIterator[SpeechEvent]:
        """Flux asynchrone des événements du modèle (audio, transcript, fin de tour)."""
        ...

    async def close(self) -> None:
        """Ferme la session et libère la connexion."""
        ...


@runtime_checkable
class TextDrivenSession(Protocol):
    """Session acceptant des tours utilisateur en TEXTE (dev sans STT/GPU).

    L'orchestrateur détecte cette capacité (isinstance) pour transmettre les répliques
    tapées (`user_text`) à l'agent afin qu'il génère une réponse conversationnelle. Les
    agents pilotés par l'audio (stub) ne l'implémentent pas.
    """

    async def send_user_text(self, text: str) -> None:
        ...


@runtime_checkable
class ContextAwareSession(Protocol):
    """Session acceptant un CONTEXTE de dialogue poussé par l'orchestrateur.

    À chaque tour, l'orchestrateur pousse l'état courant du formulaire (texte construit
    par `build_dialogue_context`) pour que le LLM sache ce qui est déjà noté et ce qui
    manque. `phase` (« collecte », « correction » ou « recap ») permet à l'agent d'adapter son
    comportement (ex. le sandwich coupe son auto-réponse en phase récap : le dialogue de
    récapitulatif est piloté par l'orchestrateur). Détection par isinstance, comme
    `TextDrivenSession` ; les agents sans LLM (stub) ne l'implémentent pas.
    """

    async def update_context(self, context: str, *, phase: str) -> None:
        ...


@runtime_checkable
class SpeakDirectSession(Protocol):
    """Session capable de PRONONCER un texte imposé par l'orchestrateur (récapitulatif).

    Le texte est émis tel quel (transcript agent + audio TTS via le flux d'événements
    existant), sans passer par le LLM. Repli orchestrateur si absent : transcript JSON
    seul (dev/stub, sans audio).
    """

    async def say(self, text: str) -> None:
        ...


@runtime_checkable
class InterruptibleSession(Protocol):
    """Session dont la réplique en cours peut être ABANDONNÉE (barge-in, VOX-22.1).

    Sans cette capacité, l'orchestrateur ne fait que taire l'audio : l'agent continue de
    générer et de synthétiser la réplique interrompue, ce qui retarde la réponse à ce que
    l'utilisateur vient de dire. L'agent qui l'implémente arrête la réplique au plus vite
    et émet `AgentTurnEnd` (l'orchestrateur réactive alors l'audio de la réplique suivante).
    """

    async def interrupt(self) -> None:
        ...


@runtime_checkable
class SpellingModeSession(Protocol):
    """Session dont le STT peut passer en consigne « lettres seulement » (LIVE-17.3).

    Pendant une épellation, la transcription doit rendre des lettres (« K, O, deux S ») et non
    des mots devinés. Avec Qwen3-Omni (EPIC 14) la consigne change ; avec Whisper on règle
    l'équivalent (seuil de fin de parole plus long). Capacité optionnelle (isinstance).

    `answering` : l'épellation vient d'être relue, on attend « oui » ou « non ». La consigne
    « lettres seulement » ferait entendre « Oui, c'est bon » comme « O, U, I… » (LIVE-20.3).
    """

    async def set_spelling_mode(self, on: bool, *, answering: bool = False) -> None:
        ...


@runtime_checkable
class SpeechAgentPort(Protocol):
    """Fabrique de sessions de dialogue, conditionnée par la persona/voix/langue.

    `hotwords` (optionnel) = lexique du formulaire transmis au STT pour biaiser la
    reconnaissance (FORM-4.2). Les agents sans STT (stub) l'ignorent.

    Attribut optionnel `server_vad: bool` (lu via `server_vad_of`) : vrai quand l'agent
    découpe lui-même la parole (VAD du backend, ex. Omni). Le client doit alors streamer le
    micro en continu, sans filtrer le silence ni envoyer `end_turn` de lui-même.
    """

    async def open(
        self,
        *,
        persona: str,
        voice: str,
        language: Language,
        hotwords: list[str] | None = None,
    ) -> SpeechSession:
        ...


def server_vad_of(agent: object) -> bool:
    """Vrai si l'agent fait la détection de parole côté serveur (attribut `server_vad`)."""
    return bool(getattr(agent, "server_vad", False))
