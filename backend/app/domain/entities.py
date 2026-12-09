"""Entités du domaine (DATA-1.1).

Dataclasses pures (stdlib uniquement). Les invariants métier sont validés dans
`__post_init__` et lèvent une `ValidationError` du domaine — jamais une erreur HTTP.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4

from app.domain.errors import ValidationError
from app.domain.value_objects import (
    WEBHOOK_EVENTS_CONFIGURABLES,
    Confidence,
    DeliveryStatus,
    FieldType,
    FormStatus,
    Language,
    SessionStatus,
    WebhookMode,
)


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


@dataclass
class FormField:
    """Un champ d'un formulaire dynamique. `description` sert à la persona ET à l'extraction."""

    name: str
    label: str
    type: FieldType
    required: bool = False
    enum_values: list[str] = field(default_factory=list)
    description: str = ""

    def __post_init__(self) -> None:
        if not self.name:
            raise ValidationError("Le nom d'un champ est obligatoire.")
        if self.type is FieldType.ENUM and not self.enum_values:
            raise ValidationError(f"Le champ enum {self.name!r} requiert des valeurs autorisées.")
        if self.type is not FieldType.ENUM and self.enum_values:
            raise ValidationError(f"Le champ {self.name!r} n'est pas de type enum mais a des valeurs.")


@dataclass
class FormDefinition:
    """Formulaire défini par l'Admin pour un compte (remplace le catalogue figé du v1)."""

    account_id: int
    form_id: str  # slug unique par compte (ex. "consultation")
    titre: str
    fields: list[FormField] = field(default_factory=list)
    langue: Language | None = None  # surcharge la langue du compte si fournie
    version: int = 1
    statut: FormStatus = FormStatus.DRAFT
    id: int | None = None

    def __post_init__(self) -> None:
        if not self.form_id:
            raise ValidationError("form_id est obligatoire.")
        noms = [f.name for f in self.fields]
        if len(noms) != len(set(noms)):
            raise ValidationError("Noms de champs dupliqués dans le formulaire.")

    @property
    def required_fields(self) -> list[str]:
        return [f.name for f in self.fields if f.required]


@dataclass
class Account:
    """Compte client B2B (une application intégratrice)."""

    nom: str
    email_contact: str
    langue: Language = Language.FR
    persona_prompt: str = ""
    voice_prompt: str = ""
    actif: bool = True
    allowed_origins: list[str] = field(default_factory=list)  # CORS par compte (SEC-2.2)
    id: int | None = None
    date_creation: datetime = field(default_factory=_now)

    def __post_init__(self) -> None:
        if not self.email_contact:
            raise ValidationError("L'email de contact est obligatoire.")


@dataclass
class ApiKey:
    """Clé API d'un compte — stockée HACHÉE (jamais en clair, cf. DATA-1.4)."""

    account_id: int
    key_prefix: str  # début de la clé, pour affichage/lookup (non secret)
    key_hash: str    # SHA-256 de la clé en clair
    label: str = "Clé principale"
    actif: bool = True
    id: int | None = None
    cree_a: datetime = field(default_factory=_now)


@dataclass
class LiveSession:
    """Session de dialogue vocal temps réel."""

    account_id: int
    form_id: str
    id: str = field(default_factory=lambda: str(uuid4()))
    statut: SessionStatus = SessionStatus.PENDING
    cree_a: datetime = field(default_factory=_now)
    expires_at: datetime | None = None


@dataclass
class UsageRecord:
    """Événement d'usage (métadonnée de facturation — aucune donnée de santé)."""

    account_id: int
    endpoint: str
    id: int | None = None
    horodatage: datetime = field(default_factory=_now)


@dataclass
class FieldValue:
    """Valeur extraite d'un champ + sa confiance.

    `source_turn` : numéro du tour de parole d'où vient la valeur (rattachement pour la
    correction finale et la réécoute du passage, EPIC 15/19). Jamais sérialisé vers le client.
    """

    valeur: object | None = None
    confiance: Confidence = Confidence.MANQUANT
    source_turn: int | None = None


@dataclass(frozen=True)
class FieldCorrection:
    """Correction d'un champ par la relecture finale de la dictée (EPIC 15).

    `type` : « contradiction » (la dictée dit autre chose plus loin), « format »
    (normalisation date/dose/unité) ou « lexique » (orthographe d'un terme connu).
    """

    champ: str
    ancienne: object | None
    nouvelle: object
    raison: str = ""
    type: str = "contradiction"


@dataclass
class FormState:
    """État courant d'un formulaire en cours de remplissage (EPIC 8)."""

    values: dict[str, FieldValue] = field(default_factory=dict)


@dataclass
class WebhookEndpoint:
    """URL de webhook déclarée par un compte (EPIC 16) : un point de livraison par compte.

    Le secret de signature ne peut pas être haché (il sert à signer) : il est stocké
    CHIFFRÉ (`secret_chiffre`) ; `secret_precedent_chiffre` reste valide pendant une
    rotation, le temps que la plateforme bascule, puis il est retiré.
    """

    account_id: int
    url: str
    secret_chiffre: str
    events: list[str] = field(default_factory=lambda: ["session.completed", "session.incomplete"])
    mode: WebhookMode = WebhookMode.LEGER
    actif: bool = True
    secret_precedent_chiffre: str | None = None
    id: int | None = None
    cree_a: datetime = field(default_factory=_now)

    def __post_init__(self) -> None:
        if not self.url.lower().startswith("https://"):
            raise ValidationError("L'URL du webhook doit être en HTTPS.")
        inconnus = [e for e in self.events if e not in WEBHOOK_EVENTS_CONFIGURABLES]
        if inconnus:
            raise ValidationError(f"Événements inconnus : {', '.join(inconnus)}.")
        if "form.updated" in self.events and self.mode is not WebhookMode.COMPLET:
            raise ValidationError(
                "form.updated contient des valeurs du formulaire : il exige le mode complet."
            )

    def wants(self, event_type: str) -> bool:
        """Le compte veut-il cet événement ? (`webhook.test` est toujours accepté.)"""
        return self.actif and (event_type == "webhook.test" or event_type in self.events)


@dataclass
class WebhookDelivery:
    """Journal d'une livraison de webhook — métadonnées seulement, JAMAIS de donnée clinique."""

    event_id: str
    account_id: int
    event_type: str
    session_id: str | None = None
    statut: DeliveryStatus = DeliveryStatus.PENDING
    tentatives: int = 0
    derniere_erreur: str = ""  # ex. « HTTP 503 », « délai dépassé » — jamais le corps
    prochain_essai: datetime | None = None
    id: int | None = None
    cree_a: datetime = field(default_factory=_now)
    maj_a: datetime = field(default_factory=_now)
