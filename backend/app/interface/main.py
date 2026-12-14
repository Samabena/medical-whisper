"""Point d'entrée FastAPI (CORE-0.1).

Assemble l'application : middlewares, handlers d'erreurs domaine, lifespan
(le warm-up du modèle viendra à l'EPIC 7). Les routers métier seront montés au fil
des EPICs via la composition root (`deps.py`).
"""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.infrastructure.config import get_settings
from app.interface.errors import enregistrer_handlers

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    debut = time.perf_counter()
    from app.infrastructure.observability.logging import setup_logging

    setup_logging()
    settings = get_settings()
    logger.info(
        "Démarrage — agent vocal=%s, langue par défaut=%s",
        settings.speech_agent,
        settings.default_language,
    )
    # EPIC 7 : warm-up du serveur modèle ici (pré-connexion WebSocket).
    worker = None
    from app.interface import deps

    if deps.webhooks_enabled():
        # Livraison des webhooks et réessais (EPIC 16) — hors requêtes HTTP.
        from app.infrastructure.webhooks.worker import WebhookWorker, build_sql_tick

        worker = WebhookWorker(
            build_sql_tick(deps.webhook_queue(), deps.webhook_sender(), deps.secret_cipher()),
            interval_s=settings.webhook_worker_interval_seconds,
        )
        worker.start()

        from app.application.webhooks.delivery import RETRY_DELAYS_S, attempts_within

        couvertes = attempts_within(settings.result_retention_seconds)
        if couvertes <= len(RETRY_DELAYS_S):
            logging.getLogger(__name__).warning(
                "RESULT_RETENTION_SECONDS=%s ne couvre que %s tentative(s) de webhook sur %s : "
                "en mode léger, une livraison plus tardive pointera vers un résultat expiré.",
                settings.result_retention_seconds, couvertes, len(RETRY_DELAYS_S) + 1,
            )
        logger.info("Webhooks actifs (file %s).", settings.webhook_queue_backend)
    await _charger_statut_du_comite(settings)
    logger.info("Prêt en %.3f s.", time.perf_counter() - debut)
    yield
    if worker is not None:
        await worker.stop()


async def _charger_statut_du_comite(settings) -> None:
    """OPS-25.4 : statut des versions en service (alertes, lexique) lu en base au démarrage."""
    from app.application.committee import LEXIQUE, VALIDEE, MedicalCommittee
    from app.infrastructure.db.committee_repo import SqlCommitteeRepo
    from app.infrastructure.db.engine import get_sessionmaker
    from app.infrastructure.stt.lexicon import load_lexicon

    try:
        async with get_sessionmaker()() as session:
            statuts = await MedicalCommittee(
                SqlCommitteeRepo(session), load_lexicon(settings.stt_lexicon_dir),
                requis=settings.committee_required_approvals,
            ).rafraichir()
    except Exception as exc:  # noqa: BLE001 — base indisponible : statuts « brouillon »
        logger.warning("Statut du comité médical illisible (%s) : référentiels en brouillon.", exc)
        return
    logger.info("Comité médical : %s", statuts)
    if settings.real_patient_data and statuts[LEXIQUE] != VALIDEE:
        logger.error("Données réelles avec un lexique NON validé par le comité médical (%s).", statuts[LEXIQUE])


def create_app() -> FastAPI:
    """Fabrique l'application (factory — facilite les tests et la configuration)."""
    settings = get_settings()
    # SEC-25.3 : en données réelles, pas de documentation interne (Admin, exploitation) ;
    # le contrat public reste servi par /v1/openapi.json et /v1/docs.
    interne = not settings.real_patient_data
    app = FastAPI(
        title="Voice-to-Form Live API", version="2.0.0", lifespan=lifespan,
        docs_url="/docs" if interne else None, redoc_url="/redoc" if interne else None,
        openapi_url="/openapi.json" if interne else None,
    )

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    from app.infrastructure.cache.memory_rate_limiter import InMemoryRateLimiter
    from app.interface.middleware import RateLimitMiddleware, SecurityHeadersMiddleware

    app.add_middleware(RateLimitMiddleware, limiter=InMemoryRateLimiter(settings.rate_limit_per_minute))
    # SEC-25.3 : connexion Admin limitée par IP, en plus de la limite générale.
    app.state.login_limiter = InMemoryRateLimiter(
        settings.admin_login_attempts_per_15_minutes, window_seconds=15 * 60
    )
    app.add_middleware(SecurityHeadersMiddleware)

    enregistrer_handlers(app)

    from app.interface.api import (
        admin,
        admin_accounts,
        admin_committee,
        admin_forms,
        admin_practitioners,
        admin_webhooks,
        integration,
        ops,
        portal,
        public,
    )
    from app.interface.ws import live

    app.include_router(integration.router)
    app.include_router(public.router)
    app.include_router(portal.router)
    app.include_router(admin.router)
    app.include_router(admin_accounts.router)
    app.include_router(admin_webhooks.router)
    app.include_router(admin_practitioners.router)
    app.include_router(admin_forms.router)
    app.include_router(admin_committee.router)
    app.include_router(ops.router)
    app.include_router(live.router)

    @app.get("/health", tags=["Ops"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
