"""Démarrage d'une session live (INT-5.1).

Vérifie que le formulaire appartient au compte, crée la session (statut `pending` + TTL),
puis émet un jeton éphémère. La langue effective = langue du formulaire sinon du compte.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.application.forms.schema import form_schema
from app.application.voices import VoiceCatalog
from app.application.ports.repositories import FormRepo, SessionRepo
from app.application.ports.token_service import EphemeralTokenPort
from app.domain.entities import Account, LiveSession
from app.domain.errors import NotFoundError, ValidationError
from app.domain.value_objects import SessionMode, SessionStatus


@dataclass(frozen=True)
class StartLiveSessionResult:
    session_id: str
    token: str
    expires_at: datetime
    language: str
    form_schema: dict
    mode: SessionMode = SessionMode.GUIDE
    voice: str | None = None


class StartLiveSession:
    def __init__(
        self,
        forms: FormRepo,
        sessions: SessionRepo,
        tokens: EphemeralTokenPort,
        ttl_seconds: int,
        voices: VoiceCatalog | None = None,
    ) -> None:
        self._forms = forms
        self._sessions = sessions
        self._tokens = tokens
        self._ttl = ttl_seconds
        self._voices = voices

    async def execute(
        self,
        account: Account,
        form_id: str,
        practitioner_id: str | None = None,
        mode: SessionMode = SessionMode.GUIDE,
        voice: str | None = None,
    ) -> StartLiveSessionResult:
        form = await self._forms.get(account.id, form_id)
        if form is None:
            raise NotFoundError(f"Formulaire {form_id!r} introuvable pour ce compte.")
        if voice and self._voices is not None and voice not in self._voices:
            raise ValidationError(f"Voix {voice!r} inconnue : voir GET /v1/voices.")

        expires_at = datetime.now(tz=timezone.utc) + timedelta(seconds=self._ttl)
        session = LiveSession(
            account_id=account.id,
            form_id=form_id,
            statut=SessionStatus.PENDING,
            expires_at=expires_at,
            practitioner_id=practitioner_id or None,  # pseudonyme validé par le domaine
            mode=mode,
            voice=voice or None,
        )
        await self._sessions.add(session)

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
        )
