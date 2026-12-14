"""Conversion ORM ↔ entités du domaine (le domaine ignore SQLAlchemy)."""

from __future__ import annotations

from app.domain.entities import (
    Account,
    AuditEvent,
    ApiKey,
    FormDefinition,
    FormField,
    LiveSession,
    PractitionerTerm,
    UsageRecord,
    WebhookDelivery,
    WebhookEndpoint,
)
from app.domain.value_objects import (
    ConsentMethod,
    DeliveryStatus,
    FieldType,
    FormStatus,
    Language,
    SessionMode,
    SessionStatus,
    TermSource,
    TermStatus,
    WebhookMode,
)
from app.infrastructure.db.models import (
    AccountORM,
    ApiKeyORM,
    FormDefinitionORM,
    LiveSessionORM,
    PractitionerTermORM,
    UsageRecordORM,
    WebhookDeliveryORM,
    WebhookEndpointORM,
)


def account_to_domain(o: AccountORM) -> Account:
    return Account(
        id=o.id,
        nom=o.nom,
        email_contact=o.email_contact,
        langue=Language(o.langue),
        persona_prompt=o.persona_prompt,
        voice_prompt=o.voice_prompt,
        actif=o.actif,
        allowed_origins=list(o.allowed_origins or []),
        date_creation=o.date_creation,
        quota_sessions_jour=o.quota_sessions_jour,
        max_sessions_simultanees=o.max_sessions_simultanees,
    )


def apply_account(o: AccountORM, e: Account) -> AccountORM:
    o.nom = e.nom
    o.email_contact = e.email_contact
    o.langue = e.langue.value
    o.persona_prompt = e.persona_prompt
    o.voice_prompt = e.voice_prompt
    o.actif = e.actif
    o.allowed_origins = list(e.allowed_origins)
    o.date_creation = e.date_creation
    o.quota_sessions_jour = e.quota_sessions_jour
    o.max_sessions_simultanees = e.max_sessions_simultanees
    return o


def apikey_to_domain(o: ApiKeyORM) -> ApiKey:
    return ApiKey(
        id=o.id,
        account_id=o.account_id,
        label=o.label,
        key_prefix=o.key_prefix,
        key_hash=o.key_hash,
        actif=o.actif,
        cree_a=o.cree_a,
        sandbox=bool(o.sandbox),
    )


def _field_to_dict(f: FormField) -> dict:
    return {
        "name": f.name,
        "label": f.label,
        "type": f.type.value,
        "required": f.required,
        "enum_values": f.enum_values,
        "description": f.description,
    }


def _field_from_dict(d: dict) -> FormField:
    return FormField(
        name=d["name"],
        label=d["label"],
        type=FieldType(d["type"]),
        required=d.get("required", False),
        enum_values=d.get("enum_values", []),
        description=d.get("description", ""),
    )


def form_to_domain(o: FormDefinitionORM) -> FormDefinition:
    return FormDefinition(
        id=o.id,
        account_id=o.account_id,
        form_id=o.form_id,
        titre=o.titre,
        fields=[_field_from_dict(d) for d in (o.fields or [])],
        langue=Language(o.langue) if o.langue else None,
        version=o.version,
        statut=FormStatus(o.statut),
    )


def apply_form(o: FormDefinitionORM, e: FormDefinition) -> FormDefinitionORM:
    o.account_id = e.account_id
    o.form_id = e.form_id
    o.titre = e.titre
    o.fields = [_field_to_dict(f) for f in e.fields]
    o.langue = e.langue.value if e.langue else None
    o.version = e.version
    o.statut = e.statut.value
    return o


def session_to_domain(o: LiveSessionORM) -> LiveSession:
    return LiveSession(
        id=o.id,
        account_id=o.account_id,
        form_id=o.form_id,
        statut=SessionStatus(o.statut),
        cree_a=o.cree_a,
        expires_at=o.expires_at,
        practitioner_id=o.practitioner_id,
        nb_epellations=o.nb_epellations or 0,
        nb_corrections=o.nb_corrections or 0,
        mode=SessionMode(o.mode or SessionMode.GUIDE.value),
        voice=o.voice,
        sandbox=bool(o.sandbox),
        ouverte_a=o.ouverte_a,
        terminee_a=o.terminee_a,
        audio_secondes=float(o.audio_secondes or 0.0),
        consentement_methode=ConsentMethod(o.consentement_methode) if o.consentement_methode else None,
        consentement_a=o.consentement_a,
        consentement_version=o.consentement_version,
    )


def usage_to_domain(o: UsageRecordORM) -> UsageRecord:
    return UsageRecord(
        id=o.id, account_id=o.account_id, endpoint=o.endpoint, horodatage=o.horodatage
    )


def audit_to_domain(o) -> AuditEvent:
    return AuditEvent(
        id=o.id, account_id=o.account_id, action=o.action, acteur=o.acteur, cible=o.cible,
        details=dict(o.details or {}), horodatage=o.horodatage,
    )


def webhook_endpoint_to_domain(o: WebhookEndpointORM) -> WebhookEndpoint:
    return WebhookEndpoint(
        id=o.id,
        account_id=o.account_id,
        url=o.url,
        secret_chiffre=o.secret_chiffre,
        secret_precedent_chiffre=o.secret_precedent_chiffre,
        events=list(o.events or []),
        mode=WebhookMode(o.mode),
        actif=o.actif,
        cree_a=o.cree_a,
    )


def apply_webhook_endpoint(o: WebhookEndpointORM, e: WebhookEndpoint) -> WebhookEndpointORM:
    o.account_id = e.account_id
    o.url = e.url
    o.secret_chiffre = e.secret_chiffre
    o.secret_precedent_chiffre = e.secret_precedent_chiffre
    o.events = list(e.events)
    o.mode = e.mode.value
    o.actif = e.actif
    o.cree_a = e.cree_a
    return o


def webhook_delivery_to_domain(o: WebhookDeliveryORM) -> WebhookDelivery:
    return WebhookDelivery(
        id=o.id,
        event_id=o.event_id,
        account_id=o.account_id,
        event_type=o.event_type,
        session_id=o.session_id,
        statut=DeliveryStatus(o.statut),
        tentatives=o.tentatives,
        derniere_erreur=o.derniere_erreur,
        prochain_essai=o.prochain_essai,
        cree_a=o.cree_a,
        maj_a=o.maj_a,
    )


def apply_webhook_delivery(o: WebhookDeliveryORM, e: WebhookDelivery) -> WebhookDeliveryORM:
    o.event_id = e.event_id
    o.account_id = e.account_id
    o.event_type = e.event_type
    o.session_id = e.session_id
    o.statut = e.statut.value
    o.tentatives = e.tentatives
    o.derniere_erreur = e.derniere_erreur[:255]
    o.prochain_essai = e.prochain_essai
    o.cree_a = e.cree_a
    o.maj_a = e.maj_a
    return o

def practitioner_term_to_domain(o: PractitionerTermORM) -> PractitionerTerm:
    return PractitionerTerm(
        id=o.id, account_id=o.account_id, practitioner_id=o.practitioner_id, term=o.term,
        domain=o.domain, source=TermSource(o.source), statut=TermStatus(o.statut),
        occurrences=o.occurrences, cree_a=o.cree_a, maj_a=o.maj_a,
    )
