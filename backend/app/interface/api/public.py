"""API publique v1 : découverte et contrat publié (API-24.1).

- GET /v1/voices        → voix proposées (identifiants stables).
- GET /v1/modes         → modes de session (guidé, ambiant, dictée).
- GET /v1/hosting       → données réelles ou fictives, région de traitement (OPS-25.2).
- GET /v1/consent       → texte d'information du patient (mode ambiant, OPS-25.1).
- GET /v1/fhir/structure-definitions → extensions FHIR de l'export (API-24.5).
- GET /v1/audit         → journal d'audit de la plateforme (API-24.2).
- GET /v1/openapi.json  → spécification OpenAPI limitée aux routes publiques
  (intégration + découverte), sans le portail Admin ni l'exploitation.
- GET /v1/docs          → documentation interactive de cette spécification.

Les routes de découverte demandent la clé API, comme le reste de l'intégration.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse

from app.application.consent import consent_info
from app.application.export.fhir import FHIR_MEDIA_TYPE, structure_definitions
from app.domain.entities import Account, AuditEvent
from app.domain.value_objects import SessionMode
from app.infrastructure.config import Settings
from app.interface import deps

API_VERSION = "1.0.0"
PUBLIC_TAGS = {"Intégration", "Découverte", "Portail développeurs"}

router = APIRouter(prefix="/v1", tags=["Découverte"])

MODES = {
    SessionMode.GUIDE: "L'agent mène la consultation : il accuse réception et pose les questions manquantes.",
    SessionMode.AMBIANT: "L'agent écoute en silence la conversation médecin-patient et ne parle qu'au récapitulatif.",
    SessionMode.DICTEE: "Le médecin dicte ; l'agent ne pose ses questions qu'en fin de dictée.",
}


@router.get("/voices")
async def lister_voix(_: Account = Depends(deps.current_account)) -> dict:
    catalogue = deps.voice_catalog()
    return {"default": catalogue.default, "voices": catalogue.public()}


@router.get("/modes")
async def lister_modes(_: Account = Depends(deps.current_account)) -> dict:
    return {
        "default": SessionMode.GUIDE.value,
        "modes": [{"id": m.value, "description": d} for m, d in MODES.items()],
    }


AVERTISSEMENT_FICTIF = (
    "Instance de démonstration : données fictives uniquement. N'y dictez aucune information "
    "sur un vrai patient."
)


def hosting_info(config: Settings) -> dict:
    """OPS-25.2 : classe de données de l'instance et région de traitement de l'audio."""
    reelles = config.real_patient_data
    return {
        "donnees": "reelles" if reelles else "fictives",
        "region": config.processing_region,
        "avertissement": None if reelles else AVERTISSEMENT_FICTIF,
    }


@router.get("/hosting")
async def hebergement(
    _: Account = Depends(deps.current_account), config: Settings = Depends(deps.settings)
) -> dict:
    """OPS-25.2 : données réelles ou fictives, région où l'audio est traité."""
    return hosting_info(config)


@router.get("/consent")
async def texte_consentement(_: Account = Depends(deps.current_account)) -> dict:
    """OPS-25.1 : texte d'information à présenter au patient avant une session ambiante,
    versionné, et méthodes de recueil acceptées par `patient_consent.method`."""
    return consent_info()


@router.get("/fhir/structure-definitions")
async def extensions_fhir(request: Request, _: Account = Depends(deps.current_account)) -> JSONResponse:
    """API-24.5 : définitions de nos extensions FHIR (Bundle), à charger une fois dans le
    validateur ou le serveur FHIR de la plateforme avant d'y déposer des dossiers."""
    definitions = structure_definitions(f"{request.url.scheme}://{request.url.netloc}")
    bundle = {"resourceType": "Bundle", "type": "collection",
              "entry": [{"fullUrl": d["url"], "resource": d} for d in definitions]}
    return JSONResponse(bundle, media_type=FHIR_MEDIA_TYPE)


@router.get("/audit")
async def journal_audit(
    limit: int = Query(50, ge=1, le=200),
    before: int | None = Query(None, description="Identifiant de la dernière entrée déjà lue (pagination)."),
    account: Account = Depends(deps.current_account),
    audit=Depends(deps.audit_repo),
) -> dict:
    """API-24.2 : journal d'audit de la plateforme, du plus récent au plus ancien.

    Métadonnées seulement (qui, quoi, quand) : jamais de valeur clinique."""
    events = await audit.list_for_account(account.id, limit=limit, before_id=before)
    return {
        "events": [audit_out(e) for e in events],
        "next_before": events[-1].id if len(events) == limit else None,
    }


def audit_out(e: AuditEvent) -> dict:
    return {
        "id": e.id, "at": e.horodatage.isoformat(), "action": e.action, "acteur": e.acteur,
        "cible": e.cible, "details": e.details,
    }


def public_openapi(app) -> dict:
    """Spécification des seules routes publiques, calculée une fois puis gardée."""
    cache = getattr(app.state, "public_openapi", None)
    if cache is None:
        complete = get_openapi(title=app.title, version=app.version, routes=app.routes)
        paths = {}
        for chemin, operations in complete.get("paths", {}).items():
            gardees = {
                verbe: op for verbe, op in operations.items()
                if PUBLIC_TAGS & set(op.get("tags", []))
            }
            if gardees:
                paths[chemin] = gardees
        cache = {
            "openapi": complete["openapi"],
            "info": {
                "title": "Djeli — API publique",
                "version": API_VERSION,
                "description": (
                    "Agent vocal de remplissage de formulaires médicaux. Authentification "
                    "server-to-server par en-tête `X-API-Key` ; le navigateur ouvre ensuite le "
                    "WebSocket `ws_url` avec le jeton éphémère. Guide et protocole WebSocket : page /docs."
                ),
            },
            "paths": paths,
            # Les schémas sont partagés : on les garde tous (sans données sensibles).
            "components": complete.get("components", {}),
        }
        app.state.public_openapi = cache
    return cache


@router.get("/openapi.json", include_in_schema=False)
async def openapi_publique(request: Request) -> JSONResponse:
    return JSONResponse(public_openapi(request.app))


@router.get("/docs", include_in_schema=False)
async def docs_publiques() -> HTMLResponse:
    return get_swagger_ui_html(openapi_url="/v1/openapi.json", title="Djeli — API publique")
