"""Tables SQLAlchemy 2.0 (DATA-1.3).

Ces modèles ORM sont **distincts** des entités du domaine : les repositories
convertissent ORM ↔ domaine (`mappers.py`). Le domaine ignore SQLAlchemy.
Les champs de formulaire sont stockés en JSON (JSONB en Postgres, JSON en SQLite).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import false as sa_false
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import JSON


class Base(DeclarativeBase):
    pass


class AccountORM(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nom: Mapped[str] = mapped_column(String(255), nullable=False)
    email_contact: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    langue: Mapped[str] = mapped_column(String(2), nullable=False, default="fr")
    persona_prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    voice_prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    actif: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    allowed_origins: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # API-24.2 : quotas de la plateforme (NULL = illimité).
    quota_sessions_jour: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_sessions_simultanees: Mapped[int | None] = mapped_column(Integer, nullable=True)
    date_creation: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    cles: Mapped[list["ApiKeyORM"]] = relationship(
        back_populates="compte", cascade="all, delete-orphan"
    )


class ApiKeyORM(Base):
    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    label: Mapped[str] = mapped_column(String(255), nullable=False, default="Clé principale")
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    actif: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sandbox: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    cree_a: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    compte: Mapped["AccountORM"] = relationship(back_populates="cles")


class FormDefinitionORM(Base):
    __tablename__ = "form_definitions"
    __table_args__ = (UniqueConstraint("account_id", "form_id", "version", name="uq_form_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    form_id: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    titre: Mapped[str] = mapped_column(String(255), nullable=False)
    langue: Mapped[str | None] = mapped_column(String(2), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    statut: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    fields: Mapped[list] = mapped_column(JSON, nullable=False, default=list)


class LiveSessionORM(Base):
    __tablename__ = "live_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    form_id: Mapped[str] = mapped_column(String(120), nullable=False)
    statut: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    cree_a: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # INNO-19.2 : pseudonyme du médecin + compteurs de session (métadonnées).
    practitioner_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    nb_epellations: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    nb_corrections: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # PROD-23.1 : mode de l'agent (guide, ambiant, dictee).
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="guide", server_default="guide")
    # API-24.1 : voix choisie par la plateforme (catalogue public).
    voice: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # API-24.3 : session ouverte avec une clé de test.
    sandbox: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    # API-24.6 : consommation (métadonnées).
    ouverte_a: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    terminee_a: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    audio_secondes: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0")
    # OPS-25.1 : consentement du patient (méthode, moment, version du texte), sans identité.
    consentement_methode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    consentement_a: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consentement_version: Mapped[str | None] = mapped_column(String(32), nullable=True)


class UsageRecordORM(Base):
    __tablename__ = "usage_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False, index=True)
    endpoint: Mapped[str] = mapped_column(String(100), nullable=False)
    horodatage: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AuditEventORM(Base):
    """Journal d'audit d'une plateforme (API-24.2) : métadonnées seulement."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    acteur: Mapped[str] = mapped_column(String(32), nullable=False)
    cible: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    horodatage: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class WebhookEndpointORM(Base):
    """Webhook d'un compte (EPIC 16). Secrets CHIFFRÉS (Fernet), jamais en clair."""

    __tablename__ = "webhook_endpoints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id"), nullable=False, unique=True, index=True
    )
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    secret_chiffre: Mapped[str] = mapped_column(Text, nullable=False)
    secret_precedent_chiffre: Mapped[str | None] = mapped_column(Text, nullable=True)
    events: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    mode: Mapped[str] = mapped_column(String(10), nullable=False, default="leger")
    actif: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    cree_a: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class WebhookDeliveryORM(Base):
    """Journal des livraisons (EPIC 16) : métadonnées seulement, aucune donnée clinique."""

    __tablename__ = "webhook_deliveries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    session_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    statut: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    tentatives: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    derniere_erreur: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    prochain_essai: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cree_a: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    maj_a: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

class PractitionerTermORM(Base):
    """Lexique propre à chaque médecin (INNO-19.2) : vocabulaire, jamais de nom de personne."""

    __tablename__ = "practitioner_terms"
    __table_args__ = (
        UniqueConstraint("account_id", "practitioner_id", "term_norm", name="uq_practitioner_term"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False, index=True)
    practitioner_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    term: Mapped[str] = mapped_column(String(120), nullable=False)
    term_norm: Mapped[str] = mapped_column(String(120), nullable=False)
    domain: Mapped[str] = mapped_column(String(20), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    statut: Mapped[str] = mapped_column(String(20), nullable=False, default="propose")
    occurrences: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    cree_a: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    maj_a: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CommitteeMemberORM(Base):
    """Médecin du comité médical (OPS-25.4)."""

    __tablename__ = "committee_members"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nom: Mapped[str] = mapped_column(String(120), nullable=False)
    specialite: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    actif: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    cree_a: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CommitteeDecisionORM(Base):
    """Avis du comité sur une version (empreinte) d'un référentiel ; historique conservé."""

    __tablename__ = "committee_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    referentiel: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("committee_members.id"), nullable=False)
    approuve: Mapped[bool] = mapped_column(Boolean, nullable=False)
    commentaire: Mapped[str] = mapped_column(Text, nullable=False, default="")
    saisi_par: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    horodatage: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
