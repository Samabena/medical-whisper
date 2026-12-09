"""Value objects du domaine — types fermés et immuables (aucune dépendance externe)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Language(str, Enum):
    """Langue d'un compte / formulaire (conditionne persona, voix, extraction)."""

    EN = "en"
    FR = "fr"


class Confidence(str, Enum):
    """Niveau de confiance d'un champ extrait (repris du v1)."""

    CONFIANT = "confiant"
    INCERTAIN = "incertain"
    MANQUANT = "manquant"


class FieldType(str, Enum):
    """Type d'un champ de formulaire dynamique."""

    STRING = "string"
    TEXT = "text"
    DATE = "date"
    INT = "int"
    NUMBER = "number"  # flottant (ex. température 38.5, poids 72.4)
    ENUM = "enum"
    BOOL = "bool"


class FormStatus(str, Enum):
    """Cycle de publication d'un formulaire."""

    DRAFT = "draft"
    PUBLISHED = "published"


class SessionStatus(str, Enum):
    """Cycle de vie d'une session live."""

    PENDING = "pending"      # jeton émis, WS pas encore ouvert
    ACTIVE = "active"        # dialogue en cours
    COMPLETED = "completed"  # formulaire requis complété
    EXPIRED = "expired"      # jeton/TTL dépassé
    CLOSED = "closed"        # fermée (déconnexion / abandon)


class WebhookMode(str, Enum):
    """Contenu des webhooks d'un compte (EPIC 16).

    LEGER (défaut) : identifiants et statut seulement, la plateforme vient chercher le
    résultat avec sa clé d'API — aucune donnée clinique dans la file de réessais.
    COMPLET : les valeurs du formulaire voyagent dans le webhook (seul mode de `form.updated`).
    """

    LEGER = "leger"
    COMPLET = "complet"


class DeliveryStatus(str, Enum):
    """État d'une livraison de webhook."""

    PENDING = "pending"        # en attente (premier envoi ou réessai programmé)
    DELIVERED = "delivered"    # réponse 2xx reçue
    ABANDONED = "abandoned"    # réessais épuisés, signalé dans l'admin
    SUPERSEDED = "superseded"  # form.updated remplacé par un état plus récent


# Événements webhook (EPIC 16). `form.updated` n'existe qu'en mode COMPLET.
WEBHOOK_EVENTS = ("form.updated", "session.completed", "session.incomplete", "webhook.test")
WEBHOOK_EVENTS_CONFIGURABLES = ("form.updated", "session.completed", "session.incomplete")


# --- Lexique structuré (LEX-18.1) ----------------------------------------------------
LEXICON_DOMAINS = ("noms", "medicaments", "pathologies", "cim10", "actes", "abreviations")


@dataclass(frozen=True)
class LexiconEntry:
    """Un terme du lexique avec son domaine, son type et sa source (traçabilité).

    - `domain` : noms, medicaments, pathologies, cim10, actes, abreviations ;
    - `type`   : prenom / nom_famille, dci / commercial, diagnostic, acte, abreviation… ;
    - `code`   : code CIM-10 d'un diagnostic ; `expansion` : sens d'une abréviation,
      ou DCI d'un nom commercial.
    Aucune donnée de patient : uniquement du vocabulaire de référence.
    """

    term: str
    domain: str
    type: str = ""
    source: str = ""
    code: str = ""
    expansion: str = ""
