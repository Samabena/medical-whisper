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
    COMPLETED = "completed"  # formulaire complet ET validé à la voix
    UNVALIDATED = "unvalidated"  # complet, mais session finie avant la validation vocale
    EXPIRED = "expired"      # jeton/TTL dépassé
    CLOSED = "closed"        # fermée (déconnexion / abandon)


class SessionMode(str, Enum):
    """Comportement de l'agent pendant la collecte (PROD-23.1). Au récap, l'agent parle toujours."""

    GUIDE = "guide"      # conversation : l'agent répond, relance et pose ses questions
    AMBIANT = "ambiant"  # consultation : l'agent écoute en silence jusqu'au récap
    DICTEE = "dictee"    # le médecin dicte : pas de conversation, questions en fin de dictée


class ConsentMethod(str, Enum):
    """Comment le consentement du patient a été recueilli (OPS-25.1, loi n° 2013-450).

    Exigé en mode ambiant : la voix du patient est captée. Seule la méthode est tracée,
    jamais l'identité du patient."""

    ORAL = "oral"              # le médecin a lu le texte d'information, le patient a accepté
    ECRIT = "ecrit"            # formulaire signé, conservé par l'établissement
    PLATEFORME = "plateforme"  # recueilli dans le logiciel de la plateforme (admission, portail)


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


# --- Lexique propre à chaque médecin (INNO-19.2) -----------------------------------------
class TermSource(str, Enum):
    """D'où vient un terme du lexique d'un praticien."""

    EPELLATION = "epellation"
    CORRECTION = "correction"
    ADMIN = "admin"


class TermStatus(str, Enum):
    """Un terme n'est utilisé qu'une fois VALIDÉ (validation obligatoire)."""

    PROPOSE = "propose"
    VALIDE = "valide"
    REJETE = "rejete"


# Jamais « noms » : le lexique d'un médecin ne contient aucun nom de personne.
PRACTITIONER_DOMAINS = ("medicaments", "cim10", "pathologies", "actes", "abreviations")
