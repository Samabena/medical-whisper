"""API d'intégration cliente — server-to-server (EPIC 5).

- POST /v1/integration/sessions          → crée une session live + jeton éphémère.
- GET  /v1/integration/sessions/{id}/result → récupère le formulaire final.

Auth par `X-API-Key` (résolu en compte). Le frontend du client ouvre ensuite le
WebSocket `ws_url` avec le `token` (EPIC 7) — la clé API ne quitte jamais son backend.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.application.export.fhir import FHIR_MEDIA_TYPE, questionnaire, questionnaire_response
from app.application.forms.schema import form_schema
from app.application.integration.forms import GetPublishedForm, ListPublishedForms
from app.application.integration.get_result import GetSessionResult
from app.application.integration.start_session import StartLiveSession
from app.application.ports.repositories import FormRepo, SessionRepo, UsageRepo
from app.application.ports.result_store import SessionResultStore
from app.application.ports.token_service import EphemeralTokenPort
from app.domain.entities import Account, ApiKey, UsageRecord
from app.domain.errors import NotFoundError
from app.domain.value_objects import ConsentMethod, SessionMode
from app.infrastructure.config import Settings
from app.interface import deps

router = APIRouter(prefix="/v1/integration", tags=["Intégration"])


class ConsentementPatient(BaseModel):
    method: ConsentMethod = Field(description="oral, ecrit ou plateforme : voir GET /v1/consent.")
    obtained_at: datetime | None = Field(None, description="Moment du recueil ; défaut : création de la session.")


class CreerSessionRequete(BaseModel):
    form_id: str
    # Pseudonyme opaque du médecin (lexique propre à chaque médecin, INNO-19.2). Jamais un nom.
    practitioner_id: str | None = None
    # PROD-23.1 : « guide » (conversation, défaut), « ambiant » (écoute silencieuse jusqu'au
    # récap) ou « dictee » (le médecin dicte, questions en fin de dictée).
    mode: SessionMode = SessionMode.GUIDE
    # API-24.1 : identifiant d'une voix de GET /v1/voices ; absent = voix par défaut.
    voice: str | None = None
    # OPS-25.1 : exigé en mode ambiant (la voix du patient est captée). Texte à présenter :
    # GET /v1/consent. Aucune identité du patient.
    patient_consent: ConsentementPatient | None = None


class CreerSessionReponse(BaseModel):
    session_id: str
    mode: SessionMode
    voice: str
    sandbox: bool = False  # API-24.3 : session ouverte avec une clé de test
    # OPS-25.1 : version du texte d'information présenté au patient (null sans consentement).
    consent_version: str | None = None
    # OPS-25.2 : « fictives » sur une instance de démo (aucun vrai patient), « reelles » sinon.
    donnees: str = "fictives"
    ws_url: str
    token: str
    language: str
    expires_at: datetime
    form_schema: dict


def _ws_url(request: Request, session_id: str) -> str:
    scheme = "wss" if request.url.scheme == "https" else "ws"
    return f"{scheme}://{request.url.netloc}/v1/live/{session_id}"


@router.get("/forms")
async def lister_formulaires(
    account: Account = Depends(deps.current_account),
    forms: FormRepo = Depends(deps.form_repo),
) -> list[dict]:
    items = await ListPublishedForms(forms).execute(account.id)
    return [{"form_id": f.form_id, "titre": f.titre} for f in items]


def _veut_fhir(request: Request, format: str | None) -> bool:
    """API-24.5 : FHIR si `?format=fhir` ou `Accept: application/fhir+json` ; JSON Djeli sinon."""
    if format is not None:
        return format.lower() == "fhir"
    return FHIR_MEDIA_TYPE in request.headers.get("accept", "")


def _base_url(request: Request) -> str:
    return f"{request.url.scheme}://{request.url.netloc}"


FORMAT_QUERY = Query(None, pattern="^(json|fhir)$", description="json (défaut) ou fhir (R4).")


@router.get("/forms/{form_id}")
async def schema_formulaire(
    form_id: str,
    request: Request,
    format: str | None = FORMAT_QUERY,
    account: Account = Depends(deps.current_account),
    forms: FormRepo = Depends(deps.form_repo),
):
    form = await GetPublishedForm(forms).execute(account.id, form_id)
    if _veut_fhir(request, format):
        return JSONResponse(questionnaire(form, _base_url(request)), media_type=FHIR_MEDIA_TYPE)
    return form_schema(form)


@router.post("/sessions", status_code=201, response_model=CreerSessionReponse)
async def creer_session(
    body: CreerSessionRequete,
    request: Request,
    account: Account = Depends(deps.current_account),
    cle: ApiKey = Depends(deps.current_api_key),
    forms: FormRepo = Depends(deps.form_repo),
    sessions: SessionRepo = Depends(deps.session_repo),
    tokens: EphemeralTokenPort = Depends(deps.token_service),
    usage: UsageRepo = Depends(deps.usage_repo),
    audit=Depends(deps.audit_repo),
    config: Settings = Depends(deps.settings),
) -> CreerSessionReponse:
    catalogue = deps.voice_catalog()
    uc = StartLiveSession(
        forms, sessions, tokens, config.session_token_ttl_seconds, catalogue, audit,
        active_window_s=config.session_active_window_seconds,
        sandbox_per_day=config.sandbox_sessions_per_day,
        consent_required=config.ambient_consent_required,
    )
    voix = body.voice or catalogue.default
    consent = body.patient_consent
    res = await uc.execute(account, body.form_id, body.practitioner_id, body.mode, voix,
                           sandbox=cle.sandbox,
                           consent=consent.method if consent else None,
                           consent_at=consent.obtained_at if consent else None)
    # Usage : métadonnée de facturation uniquement (aucune donnée clinique).
    await usage.record(UsageRecord(account_id=account.id, endpoint="session_create"))
    return CreerSessionReponse(
        session_id=res.session_id,
        mode=body.mode,
        voice=voix,
        sandbox=cle.sandbox,
        consent_version=res.consent_version,
        donnees="reelles" if config.real_patient_data else "fictives",
        ws_url=_ws_url(request, res.session_id),
        token=res.token,
        language=res.language,
        expires_at=res.expires_at,
        form_schema=res.form_schema,
    )


@router.get("/sessions/{session_id}/result")
async def recuperer_resultat(
    session_id: str,
    request: Request,
    format: str | None = FORMAT_QUERY,
    account: Account = Depends(deps.current_account),
    cle: ApiKey = Depends(deps.current_api_key),
    sessions: SessionRepo = Depends(deps.session_repo),
    results: SessionResultStore = Depends(deps.result_store),
    forms: FormRepo = Depends(deps.form_repo),
):
    uc = GetSessionResult(sessions, results)
    result = await uc.execute(account, session_id, sandbox_only=cle.sandbox)
    if not _veut_fhir(request, format):
        return result
    # API-24.5 : QuestionnaireResponse du dossier (le formulaire donne types et libellés).
    session = await sessions.get(session_id)
    form = await forms.get(account.id, session.form_id)
    if form is None:
        raise NotFoundError(f"Formulaire {session.form_id!r} introuvable : export FHIR impossible.")
    # « authored » = fin de la session (validation vocale) quand elle est connue.
    corps = questionnaire_response(form, session, result, _base_url(request), authored=session.terminee_a)
    return JSONResponse(corps, media_type=FHIR_MEDIA_TYPE)
