"""Démarrage d'une session live (INT-5.1).

Vérifie que le formulaire appartient au compte, crée la session (statut `pending` + TTL),
puis émet un jeton éphémère. La langue effective = langue du formulaire sinon du compte.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.application.consent import CONSENT_VERSION, MODES_AVEC_PATIENT
from app.application.forms.schema import form_schema
from app.application.voices import VoiceCatalog
from app.application.ports.repositories import AuditRepo, FormRepo, SessionRepo
from app.application.ports.token_service import EphemeralTokenPort
from app.domain.entities import Account, AuditEvent, LiveSession
from app.domain.errors import NotFoundError, QuotaExceededError, ValidationError
from app.domain.value_objects import ConsentMethod, SessionMode, SessionStatus


@dataclass(frozen=True)
class StartLiveSessionResult:
    session_id: str
    token: str
    expires_at: datetime
    language: str
    form_schema: dict
    mode: SessionMode = SessionMode.GUIDE
    voice: str | None = None
    consent_version: str | None = None  # OPS-25.1


class StartLiveSession:
    def __init__(
        self,
        forms: FormRepo,
        sessions: SessionRepo,
        tokens: EphemeralTokenPort,
        ttl_seconds: int,
        voices: VoiceCatalog | None = None,
        audit: AuditRepo | None = None,
        active_window_s: int = 4 * 3600,
        sandbox_per_day: int = 50,
        consent_required: bool = True,
    ) -> None:
        self._forms = forms
        self._sessions = sessions
        self._tokens = tokens
        self._ttl = ttl_seconds
        self._voices = voices
        self._audit = audit
        self._fenetre_active = active_window_s
        self._sandbox_jour = sandbox_per_day
        self._consentement_exige = consent_required

    async def execute(
        self,
        account: Account,
        form_id: str,
        practitioner_id: str | None = None,
        mode: SessionMode = SessionMode.GUIDE,
        voice: str | None = None,
        sandbox: bool = False,
        consent: ConsentMethod | None = None,
        consent_at: datetime | None = None,
    ) -> StartLiveSessionResult:
        form = await self._forms.get(account.id, form_id)
        if form is None:
            raise NotFoundError(f"Formulaire {form_id!r} introuvable pour ce compte.")
        if voice and self._voices is not None and voice not in self._voices:
            raise ValidationError(f"Voix {voice!r} inconnue : voir GET /v1/voices.")
        now = datetime.now(tz=timezone.utc)
        if consent is None and mode in MODES_AVEC_PATIENT and self._consentement_exige:
            # OPS-25.1 : la voix du patient est captée, la plateforme doit attester son accord.
            await self._journal(account.id, "session.refused", raison="consentement_absent", mode=mode.value)
            raise ValidationError(
                f"Mode {mode.value} : consentement du patient requis (loi n° 2013-450). "
                "Informez le patient avec le texte de GET /v1/consent puis passez "
                "patient_consent.method (oral, ecrit ou plateforme)."
            )
        if consent_at is not None and consent_at > now:
            raise ValidationError("patient_consent.obtained_at ne peut pas être dans le futur.")
        if sandbox:
            await self._verifier_plafond_sandbox(account, now)
        else:
            await self._verifier_quotas(account, now)

        expires_at = now + timedelta(seconds=self._ttl)
        session = LiveSession(
            account_id=account.id,
            form_id=form_id,
            statut=SessionStatus.PENDING,
            expires_at=expires_at,
            practitioner_id=practitioner_id or None,  # pseudonyme validé par le domaine
            mode=mode,
            voice=voice or None,
            sandbox=sandbox,
        )
        if consent is not None:
            session.consentement_methode = consent
            session.consentement_a = consent_at or now
            session.consentement_version = CONSENT_VERSION
        await self._sessions.add(session)
        await self._journal(account.id, "session.created", session.id, form_id=form_id,
                            mode=mode.value, voice=voice or None, sandbox=sandbox)
        if consent is not None:
            await self._journal(account.id, "consent.recorded", session.id, methode=consent.value,
                                version=CONSENT_VERSION, mode=mode.value,
                                recueilli_a=session.consentement_a.isoformat())

        jeton = self._tokens.mint(session.id, self._ttl)
        langue = (form.langue or account.langue).value
        return StartLiveSessionResult(
            session_id=session.id,
            token=jeton.token,
            expires_at=jeton.expires_at,
            language=langue,
            form_schema=form_schema(form),
            mode=mode,
            voice=voice or None,
            consent_version=session.consentement_version,
        )

    async def _verifier_quotas(self, account: Account, now: datetime) -> None:
        """API-24.2 : quotas de la plateforme (journalier UTC, sessions simultanées)."""
        q_jour = account.quota_sessions_jour
        if q_jour is not None:
            minuit = now.replace(hour=0, minute=0, second=0, microsecond=0)
            if await self._sessions.count_created_since(account.id, minuit, sandbox=False) >= q_jour:
                await self._journal(account.id, "session.refused", raison="quota_jour", limite=q_jour)
                raise QuotaExceededError(
                    f"Quota journalier atteint ({q_jour} sessions par jour) ; remise à zéro à minuit UTC."
                )
        q_simul = account.max_sessions_simultanees
        if q_simul is not None:
            if await self._sessions.count_open(account.id, now, self._fenetre_active, sandbox=False) >= q_simul:
                await self._journal(account.id, "session.refused", raison="simultanees", limite=q_simul)
                raise QuotaExceededError(
                    f"Trop de sessions ouvertes en même temps (limite {q_simul})."
                )

    async def _verifier_plafond_sandbox(self, account: Account, now: datetime) -> None:
        """API-24.3 : les clés de test ne consomment pas les quotas de production mais ont
        leur propre plafond journalier (le GPU reste partagé)."""
        minuit = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if await self._sessions.count_created_since(account.id, minuit, sandbox=True) >= self._sandbox_jour:
            await self._journal(account.id, "session.refused", raison="plafond_sandbox", limite=self._sandbox_jour)
            raise QuotaExceededError(
                f"Plafond sandbox atteint ({self._sandbox_jour} sessions de test par jour)."
            )

    async def _journal(self, account_id: int, action: str, cible: str = "", **details) -> None:
        if self._audit is not None:
            await self._audit.add(AuditEvent(
                account_id=account_id, action=action, acteur="api", cible=cible, details=details,
            ))
