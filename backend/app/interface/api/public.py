"""API publique v1 : découverte et contrat publié (API-24.1).

- GET /v1/voices        → voix proposées (identifiants stables).
- GET /v1/modes         → modes de session (guidé, ambiant, dictée).
- GET /v1/openapi.json  → spécification OpenAPI limitée aux routes publiques
  (intégration + découverte), sans le portail Admin ni l'exploitation.
- GET /v1/docs          → documentation interactive de cette spécification.

Les routes de découverte demandent la clé API, comme le reste de l'intégration.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse

from app.domain.entities import Account
from app.domain.value_objects import SessionMode
from app.interface import deps

API_VERSION = "1.0.0"
PUBLIC_TAGS = {"Intégration", "Découverte"}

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
                    "WebSocket `ws_url` avec le jeton éphémère. Protocole WebSocket : voir sdk/README.md."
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
