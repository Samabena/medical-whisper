"""Entités du domaine (DATA-1.1).

Dataclasses pures (stdlib uniquement). Les invariants métier sont validés dans
`__post_init__` et lèvent une `ValidationError` du domaine — jamais une erreur HTTP.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4

from app.domain.errors import ValidationError
from app.domain.value_objects import (
    WEBHOOK_EVENTS_CONFIGURABLES,
    Confidence,
    ConsentMethod,
    DeliveryStatus,
    FieldType,
    FormStatus,
    Language,
    PRACTITIONER_DOMAINS,
    SessionMode,
    SessionStatus,
    TermSource,
    TermStatus,
    WebhookMode,
)


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


_PSEUDONYME = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


def validate_practitioner_id(value: str) -> None:
    """Le médecin est désigné par un PSEUDONYME opaque fourni par la plateforme (INNO-19.2).

    Refusé : vide, trop long, caractères hors `[A-Za-z0-9_.:-]` (donc aucun e-mail, aucun espace
    de « Prénom Nom »), ou suite de 8 chiffres et plus (numéro de téléphone, d'ordre…).
    """
    if not _PSEUDONYME.match(value or "") or re.fullmatch(r"[\d.:+-]{8,}", value):
        raise ValidationError(
            "practitioner_id doit être un pseudonyme opaque (lettres, chiffres, _ . : -), "
            "jamais un nom, un e-mail ni un numéro."
        )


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
    # API-24.2 : quotas de la plateforme (None = illimité).
    quota_sessions_jour: int | None = None
    max_sessions_simultanees: int | None = None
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
    # API-24.3 : clé de test (sessions marquées sandbox, plafond séparé, créée en libre-service).
    sandbox: bool = False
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
    # Pseudonyme du médecin fourni par la plateforme (INNO-19.2) : jamais un nom ni un e-mail.
    practitioner_id: str | None = None
    # Compteurs de la session (métadonnées, aucune valeur clinique) : par session et par médecin.
    nb_epellations: int = 0
    nb_corrections: int = 0
    mode: SessionMode = SessionMode.GUIDE  # PROD-23.1
    voice: str | None = None  # API-24.1 : identifiant du catalogue de voix publiques
    sandbox: bool = False  # API-24.3 : session ouverte avec une clé de test
    # API-24.6 : consommation (métadonnées) — ouverture et fin du WebSocket, secondes d'audio
    # reçues du médecin. Jamais l'audio lui-même.
    ouverte_a: datetime | None = None
    terminee_a: datetime | None = None
    audio_secondes: float = 0.0
    # OPS-25.1 : consentement du patient (méthode, moment, version du texte lu). Exigé en
    # mode ambiant. Aucune donnée sur l'identité du patient.
    consentement_methode: ConsentMethod | None = None
    consentement_a: datetime | None = None
    consentement_version: str | None = None

    def __post_init__(self) -> None:
        if self.practitioner_id is not None:
            validate_practitioner_id(self.practitioner_id)


@dataclass
class AuditEvent:
    """Entrée du journal d'audit d'une plateforme (API-24.2).

    Métadonnées seulement : qui a fait quoi, sur quel objet, quand. Jamais de valeur de
    formulaire, de transcript ni d'audio.
    """

    account_id: int
    action: str  # ex. session.created, api_key.revoked, webhook.configured
    acteur: str  # « api » (clé de la plateforme), « admin » (opérateur Djeli), « systeme »
    cible: str = ""
    details: dict = field(default_factory=dict)
    id: int | None = None
    horodatage: datetime = field(default_factory=_now)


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


@dataclass
class PractitionerTerm:
    """Terme du lexique propre à un médecin (INNO-19.2) : vocabulaire, jamais une personne.

    Proposé par une épellation confirmée ou une correction finale, ou saisi par l'admin ;
    utilisé seulement une fois VALIDÉ. Le domaine « noms » est interdit par construction.
    """

    account_id: int
    practitioner_id: str
    term: str
    domain: str
    source: TermSource
    statut: TermStatus = TermStatus.PROPOSE
    occurrences: int = 1
    id: int | None = None
    cree_a: datetime = field(default_factory=_now)
    maj_a: datetime = field(default_factory=_now)

    def __post_init__(self) -> None:
        validate_practitioner_id(self.practitioner_id)
        self.term = (self.term or "").strip()
        if not self.term or len(self.term) > 120:
            raise ValidationError("Un terme du lexique fait de 1 à 120 caractères.")
        if self.domain not in PRACTITIONER_DOMAINS:
            raise ValidationError(
                f"Domaine {self.domain!r} refusé : le lexique d'un médecin n'accepte que "
                f"{', '.join(PRACTITIONER_DOMAINS)} (jamais de noms de personnes)."
            )


@dataclass
class CommitteeMember:
    """Médecin du comité médical (OPS-25.4) : valide la table des alertes et le lexique.

    Données professionnelles seulement (nom, spécialité) ; jamais de patient."""

    nom: str
    specialite: str = ""
    actif: bool = True
    id: int | None = None
    cree_a: datetime = field(default_factory=_now)

    def __post_init__(self) -> None:
        self.nom = (self.nom or "").strip()
        if not self.nom:
            raise ValidationError("Nom du médecin requis.")


@dataclass
class CommitteeDecision:
    """Avis d'un médecin du comité sur UNE version d'un référentiel (OPS-25.4).

    `version` = empreinte du contenu : toute modification du référentiel crée une nouvelle
    version, à revalider. Historique conservé : le dernier avis d'un médecin fait foi."""

    referentiel: str  # « alertes » ou « lexique »
    version: str
    member_id: int
    approuve: bool
    commentaire: str = ""
    saisi_par: str = ""  # administrateur qui a consigné l'avis
    id: int | None = None
    horodatage: datetime = field(default_factory=_now)
