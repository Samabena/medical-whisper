"""Endpoint WebSocket live `/v1/live/{session_id}` (LIVE-7.1).

Authentifie le jeton éphémère (+ usage unique + Origin), charge compte/persona/voix/
langue/formulaire, ouvre l'agent vocal et délègue le relais full-duplex à l'orchestrateur.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, WebSocket

from app.application.live.connection import AudioFrame, ClientMessage, Closed, Control
from app.application.live.orchestrator import RunLiveDialogue
from app.application.ports.corrector import FormCorrectorPort
from app.application.ports.extractor import FormExtractorPort
from app.application.ports.metrics import Metrics
from app.application.ports.replay import ReplayGuard
from app.application.ports.repositories import AccountRepo, AuditRepo, FormRepo, SessionRepo
from app.application.ports.result_store import SessionResultStore
from app.application.ports.speech_agent import SpeechAgentPort, server_vad_of
from app.application.coherence.checker import CoherenceChecker
from app.application.lexicon.practitioner import PractitionerLexicon
from app.application.ports.webhooks import SessionEventsPort
from app.application.ports.token_service import EphemeralTokenPort
from app.domain.errors import UnauthorizedError
from app.domain.entities import AuditEvent
from app.domain.value_objects import SessionStatus
from app.infrastructure.config import Settings
from app.interface import deps

logger = logging.getLogger(__name__)
router = APIRouter()

# Codes de fermeture WebSocket applicatifs (4000-4999 = usage privé).
WS_UNAUTHORIZED = 4401
WS_FORBIDDEN = 4403
WS_NOT_FOUND = 4404


WS_POLICY = 1008  # violation de politique (RFC 6455)
WS_TOO_BIG = 1009


@dataclass(frozen=True)
class AudioLimits:
    """Garde-fous contre un client qui inonde le serveur (audit du 2026-12-18).

    Chaque trame audio passe par la VAD puis Omni (GPU) : sans plafond, un client pourrait
    envoyer des heures d'audio en quelques secondes, ou garder une session ouverte sans fin.
    0 désactive le contrôle correspondant."""

    bytes_per_s: int = 32_000  # PCM16 mono à 16 kHz
    max_frame_bytes: int = 256_000
    rate_factor: float = 2.0  # débit toléré, en multiple du temps réel…
    burst_s: float = 10.0  # …plus une avance fixe (tampon du navigateur à la reprise)
    max_session_s: float = 3600.0


class StarletteClientConnection:
    """Adapter du WebSocket Starlette vers le port `ClientConnection`."""

    def __init__(
        self, ws: WebSocket, limits: AudioLimits | None = None, clock=time.monotonic
    ) -> None:
        self._ws = ws
        self._limits = limits or AudioLimits()
        self._clock = clock
        self._debut = clock()
        self.audio_bytes = 0  # API-24.6 : volume d'audio reçu (compté, jamais gardé)

    def _violation(self, n: int) -> tuple[int, str] | None:
        lim, ecoule = self._limits, self._clock() - self._debut
        if lim.max_session_s and ecoule > lim.max_session_s:
            return WS_POLICY, f"durée maximale de session atteinte ({lim.max_session_s:.0f} s)"
        if lim.max_frame_bytes and n > lim.max_frame_bytes:
            return WS_TOO_BIG, f"trame audio trop grosse ({n} octets)"
        permis = (ecoule * lim.rate_factor + lim.burst_s) * lim.bytes_per_s
        if lim.rate_factor and self.audio_bytes > permis:
            return WS_POLICY, "audio envoyé plus vite que le temps réel"
        return None

    async def receive(self) -> ClientMessage:
        msg = await self._ws.receive()
        if msg.get("type") == "websocket.disconnect":
            return Closed()
        if msg.get("bytes") is not None:
            self.audio_bytes += len(msg["bytes"])
            refus = self._violation(len(msg["bytes"]))
            if refus is not None:
                logger.warning("Session WebSocket fermée : %s", refus[1])
                try:
                    await self._ws.close(refus[0])
                except Exception:  # noqa: BLE001 - déjà fermée
                    pass
                return Closed()
            return AudioFrame(msg["bytes"])
        if msg.get("text") is not None:
            try:
                return Control(json.loads(msg["text"]))
            except ValueError:
                return Control({})
        return Control({})

    async def send_audio(self, data: bytes) -> None:
        await self._ws.send_bytes(data)

    async def send_json(self, msg: dict) -> None:
        await self._ws.send_text(json.dumps(msg))

    async def close(self, code: int = 1000) -> None:
        await self._ws.close(code)


def _expiree(expires_at) -> bool:
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return datetime.now(tz=timezone.utc) > expires_at


@router.websocket("/v1/live/{session_id}")
async def live(
    websocket: WebSocket,
    session_id: str,
    token: str = Query(...),
    tokens: EphemeralTokenPort = Depends(deps.token_service),
    replay: ReplayGuard = Depends(deps.replay_guard),
    sessions: SessionRepo = Depends(deps.session_repo),
    accounts: AccountRepo = Depends(deps.account_repo),
    forms: FormRepo = Depends(deps.form_repo),
    agent: SpeechAgentPort = Depends(deps.speech_agent),
    results: SessionResultStore = Depends(deps.result_store),
    extractor: FormExtractorPort = Depends(deps.extractor),
    corrector: FormCorrectorPort | None = Depends(deps.corrector),
    coherence: CoherenceChecker | None = Depends(deps.coherence_checker),
    events: SessionEventsPort | None = Depends(deps.session_events),
    metrics: Metrics = Depends(deps.metrics),
    config: Settings = Depends(deps.settings),
    practitioner_lexicon: PractitionerLexicon = Depends(deps.practitioner_lexicon),
    audit: AuditRepo = Depends(deps.audit_repo),
) -> None:
    # 1) Jeton : signature/expiration + correspondance session + usage unique.
    try:
        claims = tokens.verify(token)
    except UnauthorizedError:
        await websocket.close(code=WS_UNAUTHORIZED)
        return
    if claims.session_id != session_id:
        await websocket.close(code=WS_UNAUTHORIZED)
        return
    if not await replay.try_consume(claims.jti):
        await websocket.close(code=WS_UNAUTHORIZED)
        return

    # 2) Chargement session/compte/formulaire.
    session = await sessions.get(session_id)
    if session is None or _expiree(session.expires_at):
        await websocket.close(code=WS_NOT_FOUND)
        return
    account = await accounts.get(session.account_id)
    form = await forms.get(session.account_id, session.form_id)
    if account is None or not account.actif or form is None:
        await websocket.close(code=WS_NOT_FOUND)
        return

    # 3) Origin : allowlist par compte si définie, sinon allowlist globale.
    allowlist = account.allowed_origins or config.cors_origins
    if allowlist:
        if websocket.headers.get("origin") not in allowlist:
            await websocket.close(code=WS_FORBIDDEN)
            return

    # 4) Ouverture de l'agent vocal (persona/voix/langue résolues).
    await websocket.accept()
    # API-24.2 : la session compte désormais comme « ouverte » (quota de sessions simultanées)
    # jusqu'à sa clôture (completed / closed).
    session.statut = SessionStatus.ACTIVE
    session.ouverte_a = datetime.now(tz=timezone.utc)
    try:
        await sessions.update(session)
    except Exception as exc:  # noqa: BLE001 — le quota ne doit pas empêcher la consultation
        logger.warning("Session %s : statut actif non enregistré (%s)", session.id, exc)
    # Premier message : le mode d'écoute. Avec `server_vad`, le serveur découpe la parole
    # (Silero) ; le client streame alors le micro en continu, sans filtrer le silence ni
    # envoyer `end_turn` de lui-même (sinon il couperait les pauses, ex. l'épellation à 1,5 s).
    await websocket.send_text(
        json.dumps({"type": "session_config", "server_vad": server_vad_of(agent)})
    )
    langue = form.langue or account.langue
    from app.application.forms.prompt_builder import build_hotwords, build_persona

    persona = account.persona_prompt or build_persona(form)
    hotwords = build_hotwords(form)  # lexique du formulaire → biais STT (FORM-4.2)
    # Lexique propre au médecin (INNO-19.2) : ses termes VALIDÉS passent juste après ceux du
    # formulaire (hotwords) et rejoignent la recherche phonétique de la session.
    perso = await practitioner_lexicon.validated_entries(session.account_id, session.practitioner_id)
    hotwords += [e.term for e in perso if e.term.casefold() not in {h.casefold() for h in hotwords}]
    index = deps.phonetic_index()
    if index is not None and perso:
        index = index.with_extra(perso)
    # Voix choisie par la plateforme (API-24.1) → voix du moteur ; sinon celle du compte.
    choisie = deps.voice_catalog().get(session.voice)
    voix = (choisie.tts if choisie else "") or account.voice_prompt
    agent_session = await agent.open(
        persona=persona, voice=voix, language=langue, hotwords=hotwords
    )
    metrics.incr("ws_connections")

    conn = StarletteClientConnection(websocket, AudioLimits(
        bytes_per_s=2 * config.client_audio_sample_rate,
        max_frame_bytes=config.ws_max_frame_bytes,
        rate_factor=config.ws_audio_rate_factor,
        max_session_s=config.live_session_max_seconds,
    ))
    uc = RunLiveDialogue(
        extractor,
        results,
        sessions,
        max_user_turns=config.max_user_turns,
        metrics=metrics,
        turns_per_field=config.turns_per_field,
        max_recap_turns=config.max_recap_turns,
        log_transcripts=config.log_transcripts,
        speculative_trigger=config.speculative_trigger,
        barge_in=config.barge_in,
        barge_in_rms=config.barge_in_rms_threshold,
        barge_in_min_ms=config.barge_in_min_voiced_ms,
        backchannel=config.backchannel,
        backchannel_text=config.backchannel_text,
        corrector=corrector,
        events=events,
        max_questions=config.agent_max_questions,
        max_spellings=config.agent_max_spellings,
        lexicon=index,
        practitioner_lexicon=practitioner_lexicon,
        coherence=coherence,
        replay_max_bytes=config.replay_buffer_seconds * config.client_audio_sample_rate * 2,
        replay_turn_bytes=config.replay_turn_seconds * config.client_audio_sample_rate * 2,
        replay_sample_rate=config.client_audio_sample_rate,
        question_voice_rms=config.barge_in_rms_threshold,
    )
    try:
        await uc.execute(conn, agent_session, form, session, language=langue)
    except Exception:  # noqa: BLE001
        # SEC-25.3 : le détail (adresses internes, messages des modèles) reste dans les journaux ;
        # le navigateur reçoit un message générique et la référence de la session.
        logger.exception("Erreur dialogue live %s", session_id)
        try:
            await conn.send_json({
                "type": "error",
                "message": f"Erreur interne : session interrompue (référence {session_id}).",
            })
            await conn.close()
        except Exception:  # noqa: BLE001
            pass
    finally:
        await _enregistrer_consommation(session, conn, config, sessions, audit)


async def _enregistrer_consommation(session, conn, config, sessions, audit) -> None:
    """API-24.6 : fin de session, secondes d'audio du médecin, trace d'audit (métadonnées)."""
    session.terminee_a = datetime.now(tz=timezone.utc)
    session.audio_secondes = round(conn.audio_bytes / (2 * config.client_audio_sample_rate), 2)
    duree = (session.terminee_a - session.ouverte_a).total_seconds() if session.ouverte_a else 0.0
    try:
        await sessions.update(session)
        await audit.add(AuditEvent(
            account_id=session.account_id, action="session.ended", acteur="systeme", cible=session.id,
            details={"statut": session.statut.value, "audio_s": session.audio_secondes,
                     "duree_s": round(duree, 1), "sandbox": session.sandbox},
        ))
    except Exception as exc:  # noqa: BLE001 — la consommation ne doit pas casser la clôture
        logger.warning("Session %s : consommation non enregistrée (%s)", session.id, exc)
