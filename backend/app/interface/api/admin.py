"""API d'administration — authentification (SEC-2.1).

Login par mot de passe → paire de jetons JWT (access court + refresh long).
`require_admin` (exporté via deps) protège les routes admin des EPICs 3/4.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app.application.admin.auth import AdminAuthenticator
from app.application.ports.admin_tokens import AdminTokenService
from app.infrastructure.config import Settings
from app.domain.errors import QuotaExceededError, UnauthorizedError
from app.interface import deps

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/api", tags=["Admin"])


class LoginRequete(BaseModel):
    password: str


class RefreshRequete(BaseModel):
    refresh_token: str


class TokensReponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class AccessReponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


@router.post("/login", response_model=TokensReponse)
async def login(
    body: LoginRequete,
    request: Request,
    auth: AdminAuthenticator = Depends(deps.admin_authenticator),
    tokens: AdminTokenService = Depends(deps.admin_token_service),
    config: Settings = Depends(deps.settings),
) -> TokensReponse:
    # SEC-25.3 : tentatives limitées par IP (force brute) ; argon2 hors de la boucle asynchrone,
    # sinon chaque essai gèle un instant les sessions vocales en cours.
    ip = request.client.host if request.client else "anon"
    if not await request.app.state.login_limiter.allow(ip):
        logger.warning("Admin : trop de tentatives de connexion depuis %s", ip)
        raise QuotaExceededError("Trop de tentatives de connexion : réessayez dans 15 minutes.")
    try:
        await run_in_threadpool(auth.authenticate, body.password)  # lève 401 si incorrect
    except UnauthorizedError:
        logger.warning("Admin : mot de passe refusé depuis %s", ip)
        raise
    access, refresh = tokens.issue_pair(config.admin_email)
    return TokensReponse(access_token=access, refresh_token=refresh)


@router.post("/refresh", response_model=AccessReponse)
async def refresh(
    body: RefreshRequete,
    tokens: AdminTokenService = Depends(deps.admin_token_service),
) -> AccessReponse:
    return AccessReponse(access_token=tokens.refresh(body.refresh_token))


@router.get("/me")
async def me(admin: str = Depends(deps.require_admin)) -> dict:
    return {"admin": admin}
