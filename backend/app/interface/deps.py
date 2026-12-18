"""Composition root — câblage des adapters vers les ports (DI FastAPI).

Centralise l'instanciation : repos request-scoped (une `AsyncSession` partagée par
requête grâce au cache de dépendances de FastAPI), services singletons, et résolution
du compte courant depuis la clé API.
"""

from __future__ import annotations

from functools import lru_cache
from typing import AsyncIterator

from fastapi import Depends
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.admin.auth import AdminAuthenticator
from app.application.integration.authenticate import authenticate_key
from app.application.ports.admin_tokens import AdminTokenService
from app.application.ports.corrector import FormCorrectorPort
from app.application.ports.extractor import FormExtractorPort
from app.application.ports.metrics import Metrics
from app.application.ports.rate_limiter import RateLimiter
from app.application.ports.replay import ReplayGuard
from app.application.ports.security import PasswordHasher
from app.application.ports.repositories import (
    AccountRepo,
    ApiKeyRepo,
    FormRepo,
    PractitionerTermRepo,
    SessionRepo,
    UsageRepo,
    WebhookDeliveryRepo,
    WebhookEndpointRepo,
)
from app.application.coherence.checker import CoherenceChecker
from app.application.lexicon.practitioner import PractitionerLexicon
from app.application.ports.result_store import SessionResultStore
from app.application.ports.security import KeyHasher, SecretCipher
from app.application.ports.webhooks import (
    SessionEventsPort,
    WebhookQueuePort,
    WebhookSenderPort,
)
from app.application.ports.speech_agent import SpeechAgentPort
from app.application.ports.token_service import EphemeralTokenPort
from app.domain.entities import Account, ApiKey
from app.infrastructure.config import Settings, get_settings
from app.infrastructure.db.engine import get_sessionmaker
from app.infrastructure.db.repositories import (
    SqlAccountRepo,
    SqlApiKeyRepo,
    SqlFormRepo,
    SqlPractitionerTermRepo,
    SqlSessionRepo,
    SqlUsageRepo,
    SqlAuditRepo,
    SqlWebhookDeliveryRepo,
    SqlWebhookEndpointRepo,
)
from app.application.forms.extractor import FormExtractor
from app.infrastructure.cache.memory_rate_limiter import InMemoryRateLimiter
from app.infrastructure.extraction.factory import (
    build_coherence_checker,
    build_corrector,
    build_flat_extractor,
)
from app.infrastructure.live.replay_guard import InMemoryReplayGuard
from app.infrastructure.observability.metrics import InMemoryMetrics
from app.infrastructure.security.admin_tokens import JwtAdminTokenService
from app.infrastructure.security.passwords import Argon2PasswordHasher
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.security.hashing import Sha256KeyHasher
from app.infrastructure.security.jwt_tokens import JwtTokenService
from app.infrastructure.speech.factory import build_speech_agent


def settings() -> Settings:
    return get_settings()


# --- Singletons --------------------------------------------------------------
@lru_cache
def speech_agent() -> SpeechAgentPort:
    return build_speech_agent(get_settings())


@lru_cache
def token_service() -> EphemeralTokenPort:
    return JwtTokenService(get_settings().jwt_secret)


@lru_cache
def voice_catalog():
    """Catalogue des voix publiques (API-24.1), lu dans la configuration."""
    from app.application.voices import VoiceCatalog

    s = get_settings()
    return VoiceCatalog(s.voices, s.default_voice)


@lru_cache
def result_store() -> SessionResultStore:
    return InMemorySessionResultStore(get_settings().result_retention_seconds)


@lru_cache
def metrics() -> Metrics:
    return InMemoryMetrics()


@lru_cache
def key_hasher() -> KeyHasher:
    return Sha256KeyHasher()


@lru_cache
def replay_guard() -> ReplayGuard:
    return InMemoryReplayGuard()


@lru_cache
def extractor() -> FormExtractorPort:
    """Extraction structurée : logique applicative + backend LLM configurable (null/ollama)."""
    return FormExtractor(build_flat_extractor(get_settings()))


@lru_cache
def phonetic_index():
    """Index phonétique du lexique (LEX-18.2), construit une fois ; None si lexique désactivé."""
    s = get_settings()
    if not s.stt_lexicon_enabled or s.phonetic_threshold <= 0:
        return None
    from app.application.lexicon.phonetic import PhoneticIndex
    from app.infrastructure.stt.lexicon import load_lexicon

    return PhoneticIndex(load_lexicon(s.stt_lexicon_dir).entries, threshold=s.phonetic_threshold)


def webhooks_enabled() -> bool:
    """Webhooks actifs seulement si la clé de chiffrement des secrets est fournie."""
    return bool(get_settings().webhook_enc_key)


@lru_cache
def secret_cipher() -> SecretCipher:
    from app.infrastructure.security.cipher import FernetSecretCipher

    return FernetSecretCipher(get_settings().webhook_enc_key)


@lru_cache
def webhook_queue() -> WebhookQueuePort:
    s = get_settings()
    if s.webhook_queue_backend == "redis":
        from redis.asyncio import Redis

        from app.infrastructure.webhooks.queue import RedisWebhookQueue

        return RedisWebhookQueue(Redis.from_url(s.redis_url))
    from app.infrastructure.webhooks.queue import InMemoryWebhookQueue

    return InMemoryWebhookQueue()


@lru_cache
def webhook_sender() -> WebhookSenderPort:
    from app.infrastructure.webhooks.sender import HttpxWebhookSender

    return HttpxWebhookSender(
        allow_private_networks=get_settings().webhook_allow_private_networks
    )


@lru_cache
def corrector() -> FormCorrectorPort | None:
    """Correcteur final avant le récap (EPIC 15) ; None si CORRECTOR_BACKEND=none."""
    return build_corrector(get_settings())


@lru_cache
def _coherence_checker_construit() -> CoherenceChecker | None:
    return build_coherence_checker(get_settings())


def coherence_checker() -> CoherenceChecker | None:
    """Alertes de cohérence au récap (INNO-19.3) ; None si COHERENCE_ALERTS=false.

    OPS-25.4 : en données réelles, une table d'alertes non validée par le comité médical
    n'est pas utilisée (pas d'alerte « brouillon » devant un vrai patient)."""
    from app.application.committee import ALERTES, VALIDEE, statut_en_service

    if get_settings().real_patient_data and statut_en_service(ALERTES) != VALIDEE:
        return None
    return _coherence_checker_construit()


@lru_cache
def password_hasher() -> PasswordHasher:
    return Argon2PasswordHasher()


@lru_cache
def admin_authenticator() -> AdminAuthenticator:
    s = get_settings()
    return AdminAuthenticator(password_hasher(), s.admin_password_hash, s.admin_password)


@lru_cache
def admin_token_service() -> AdminTokenService:
    s = get_settings()
    return JwtAdminTokenService(s.jwt_secret, s.admin_access_ttl_minutes, s.admin_refresh_ttl_days)


@lru_cache
def rate_limiter() -> RateLimiter:
    return InMemoryRateLimiter(get_settings().rate_limit_per_minute)


_bearer = HTTPBearer(auto_error=False)


async def require_admin(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    tokens: AdminTokenService = Depends(admin_token_service),
) -> str:
    from app.domain.errors import UnauthorizedError

    if creds is None:
        raise UnauthorizedError("Jeton admin manquant.")
    return tokens.verify_access(creds.credentials)


# --- Repos request-scoped ----------------------------------------------------
async def db_session() -> AsyncIterator[AsyncSession]:
    maker = get_sessionmaker()
    async with maker() as session:
        yield session


def account_repo(session: AsyncSession = Depends(db_session)) -> AccountRepo:
    return SqlAccountRepo(session)


def apikey_repo(session: AsyncSession = Depends(db_session)) -> ApiKeyRepo:
    return SqlApiKeyRepo(session)


def form_repo(session: AsyncSession = Depends(db_session)) -> FormRepo:
    return SqlFormRepo(session)


def session_repo(session: AsyncSession = Depends(db_session)) -> SessionRepo:
    return SqlSessionRepo(session)


def usage_repo(session: AsyncSession = Depends(db_session)) -> UsageRepo:
    return SqlUsageRepo(session)


def audit_repo(session: AsyncSession = Depends(db_session)):
    """Journal d'audit par plateforme (API-24.2)."""
    return SqlAuditRepo(session)


def committee_repo(session: AsyncSession = Depends(db_session)):
    """Comité médical (OPS-25.4)."""
    from app.infrastructure.db.committee_repo import SqlCommitteeRepo

    return SqlCommitteeRepo(session)


def medical_committee(repo=Depends(committee_repo)):
    """Validation de la table des alertes et du lexique en service (OPS-25.4)."""
    from app.application.committee import MedicalCommittee
    from app.infrastructure.stt.lexicon import load_lexicon

    s = get_settings()
    return MedicalCommittee(repo, load_lexicon(s.stt_lexicon_dir), requis=s.committee_required_approvals)


def webhook_endpoint_repo(session: AsyncSession = Depends(db_session)) -> WebhookEndpointRepo:
    return SqlWebhookEndpointRepo(session)


def webhook_delivery_repo(session: AsyncSession = Depends(db_session)) -> WebhookDeliveryRepo:
    return SqlWebhookDeliveryRepo(session)


def practitioner_term_repo(session: AsyncSession = Depends(db_session)) -> PractitionerTermRepo:
    return SqlPractitionerTermRepo(session)


def practitioner_lexicon(
    repo: PractitionerTermRepo = Depends(practitioner_term_repo),
) -> PractitionerLexicon:
    """Lexique propre à chaque médecin (INNO-19.2)."""
    return PractitionerLexicon(repo)


def session_events(
    endpoints: WebhookEndpointRepo = Depends(webhook_endpoint_repo),
    deliveries: WebhookDeliveryRepo = Depends(webhook_delivery_repo),
) -> SessionEventsPort | None:
    """Publication des webhooks de session (INT-16.4) ; None si les webhooks sont désactivés."""
    if not webhooks_enabled():
        return None
    from app.application.webhooks.publisher import WebhookPublisher

    return WebhookPublisher(endpoints, deliveries, webhook_queue())


# --- Compte courant (auth clé API) ------------------------------------------
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def current_client(
    cle: str | None = Depends(_api_key_header),
    accounts: AccountRepo = Depends(account_repo),
    keys: ApiKeyRepo = Depends(apikey_repo),
    hasher: KeyHasher = Depends(key_hasher),
) -> tuple[Account, ApiKey]:
    """Compte ET clé utilisée (sandbox ou production, API-24.3) ; résolu une fois par requête."""
    return await authenticate_key(cle, accounts, keys, hasher)


async def current_account(client: tuple[Account, ApiKey] = Depends(current_client)) -> Account:
    return client[0]


async def current_api_key(client: tuple[Account, ApiKey] = Depends(current_client)) -> ApiKey:
    return client[1]
