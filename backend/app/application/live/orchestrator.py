"""Relais full-duplex client ↔ agent vocal (LIVE-7.2).

Deux boucles concurrentes :
- `from_client` : audio micro → agent ; contrôle (`end_turn`/`stop`/`user_text`).
- `from_agent`  : audio agent → client ; transcript → client + extracteur → `form_state`.

Un tour utilisateur (qu'il vienne de la voix transcrite OU d'un message texte de test)
est traité par `process_user` : extraction, émission `form_state`, machine à états
`collecte → recap`. La complétion des champs requis ne CLÔT PLUS la session : elle fait
passer en phase récapitulatif (l'agent relit les valeurs et demande confirmation) ; seule
la VALIDATION VOCALE de l'utilisateur (« oui c'est bon ») déclenche le `final`. En phase
récap, les corrections peuvent écraser un champ déjà confiant (`allow_overwrite`).
La première boucle qui se termine arrête proprement l'autre.
"""

from __future__ import annotations

import array
import asyncio
import base64
import logging
import math
import sys
import time
from dataclasses import replace
from typing import Callable

from app.application.live.audio_buffer import AudioBuffer
from app.application.live.completion import form_state_to_dict, is_complete
from app.application.live.confirmation import detect_intent, detect_value_answer
from app.application.live.connection import AudioFrame, ClientConnection, Closed, Control
from app.application.live.context import build_dialogue_context
from app.application.live.correction import apply_corrections, corrections_to_dicts
from app.application.forms.prompt_builder import field_domains
from app.application.coherence.checker import CoherenceChecker
from app.application.coherence.rules import CoherenceAlert, build_alerts_notice, reconcile
from app.application.lexicon.phonetic import PhoneticIndex, build_proposal
from app.application.lexicon.practitioner import (
    IdentityTermRefused,
    PractitionerLexicon,
    identity_values,
)
from app.application.live.questions import (
    PendingQuestion,
    QuestionQueue,
    dictation_over,
    is_later,
    uncertain_question,
)
from app.application.live.spelling import assemble_spelling
from app.application.live.spelling_mode import (
    SpellingState,
    build_spell_giveup,
    build_spell_listen,
    build_spell_readback,
    build_spell_request,
    build_spell_retry,
    format_spelled,
    is_spellable,
    merge_spelled,
    spelling_step,
    strip_spell_trigger,
    target_field,
    wants_to_spell,
)
from app.application.live.transcript import SessionTranscript, tag_source_turn
from app.application.live.turn_timing import TurnTiming
from app.application.live.recap import (
    build_clarification_request,
    build_confirmation_reprompt,
    build_correction_ack,
    build_correction_wait,
    build_recap,
    build_service_unavailable,
    build_turn_limit_notice,
)
from app.application.ports.corrector import FormCorrectorPort
from app.application.ports.extractor import FormExtractorPort
from app.application.ports.metrics import Metrics
from app.application.ports.repositories import SessionRepo
from app.application.ports.result_store import SessionResultStore
from app.application.ports.tts import TTS_SAMPLE_RATE
from app.application.ports.webhooks import SessionEventsPort
from app.application.ports.speech_agent import (
    LLM_UNAVAILABLE,
    AgentTurnEnd,
    AudioChunk,
    Backchannel,
    ContextAwareSession,
    InterruptibleSession,
    SpeakDirectSession,
    SpeechEndpoint,
    SpellingModeSession,
    SpeechError,
    SpeechSession,
    TextDrivenSession,
    Transcript,
)
from app.domain.entities import (
    FieldCorrection,
    FieldValue,
    FormDefinition,
    FormState,
    LiveSession,
)
from app.domain.value_objects import Confidence, Language, SessionMode, SessionStatus, TermSource

logger = logging.getLogger(__name__)

# Domaines du lexique où une valeur est confrontée à la recherche phonétique (LEX-18.2).
_DOMAINES_PHONETIQUES = ("noms", "medicaments", "cim10", "pathologies")


def _rms_pcm16(frame: bytes) -> float:
    """Énergie (RMS) d'une trame PCM signée 16 bits little-endian.

    Sert de VAD léger pour le barge-in : les trames de silence ont un RMS ~0, la parole
    un RMS élevé. 0.0 si trame vide/incomplète. Stdlib uniquement (pas de numpy backend)."""
    n = len(frame) - (len(frame) % 2)
    if n <= 0:
        return 0.0
    echantillons = array.array("h")
    echantillons.frombytes(frame[:n])
    if sys.byteorder == "big":  # l'entrée (navigateur) est little-endian
        echantillons.byteswap()
    somme = 0
    for s in echantillons:
        somme += s * s
    return math.sqrt(somme / len(echantillons))


class RunLiveDialogue:
    def __init__(
        self,
        extractor: FormExtractorPort,
        results: SessionResultStore,
        sessions: SessionRepo,
        max_user_turns: int = 12,
        metrics: Metrics | None = None,
        *,
        turns_per_field: int = 0,
        max_recap_turns: int = 6,
        log_transcripts: bool = False,
        speculative_trigger: bool = False,
        barge_in: bool = False,
        barge_in_rms: float = 900.0,
        barge_in_min_ms: int = 280,
        backchannel: bool = False,
        backchannel_text: str = "D'accord…",
        fallback_timeout_s: float = 10.0,
        transcript_factory: Callable[[], SessionTranscript] = SessionTranscript,
        corrector: FormCorrectorPort | None = None,
        events: SessionEventsPort | None = None,
        max_questions: int = 0,
        question_voice_rms: float = 900.0,
        speech_hold_s: float = 0.6,
        max_spellings: int = 0,
        lexicon: PhoneticIndex | None = None,
        replay_max_bytes: int = 0,
        replay_turn_bytes: int = 0,
        replay_sample_rate: int = 16_000,
        practitioner_lexicon: PractitionerLexicon | None = None,
        coherence: CoherenceChecker | None = None,
    ) -> None:
        self._extractor = extractor
        self._results = results
        self._sessions = sessions
        # Garde-fou anti-boucle de la collecte : au moins `max_user_turns`, relevé à
        # `turns_per_field` tours par champ pour un long formulaire (0 = plafond fixe).
        self._max_turns = max_user_turns
        self._turns_per_field = turns_per_field
        # Récapitulatif : le plafond global ne s'y applique PAS (le médecin doit toujours
        # pouvoir valider) ; seuls les tours sans correction ni validation sont comptés.
        self._max_recap_turns = max_recap_turns
        # Diagnostic de développement (données fictives) : paroles écrites dans les journaux.
        self._log_transcripts = log_transcripts
        self._metrics = metrics
        # Leviers de latence (LIVE-7.4), désactivés par défaut — câblés depuis la config.
        self._speculative = speculative_trigger
        self._barge_in = barge_in
        self._barge_in_rms = barge_in_rms
        self._barge_in_min_ms = barge_in_min_ms
        self._backchannel_on = backchannel
        self._backchannel_text = backchannel_text
        # Délai max pour prononcer le message de secours avant clôture (LIVE-12.5).
        self._fallback_timeout_s = fallback_timeout_s
        # Dictée de la session, en mémoire seulement (LIVE-15.1) ; vidée à la clôture.
        self._transcript_factory = transcript_factory
        # Correction finale avant le récap (LIVE-15.2) ; None = récap direct (comportement v1).
        self._corrector = corrector
        # Webhooks vers la plateforme (INT-16.4) ; None = aucun événement publié.
        self._events = events
        # Questions de l'agent posées aux pauses (LIVE-17.1) ; 0 = désactivé.
        self._max_questions = max_questions
        # « L'utilisateur parle » = trame voisée (RMS ≥ seuil) depuis moins de `speech_hold_s`.
        self._question_voice_rms = question_voice_rms
        self._speech_hold_s = speech_hold_s
        # Épellations par session (LIVE-17.3) ; 0 = désactivé.
        self._max_spellings = max_spellings
        # Recherche phonétique dans le lexique (LEX-18.2) ; None = pas de proposition.
        self._lexicon = lexicon
        # Réécoute du passage douteux (INNO-19.1) : plafonds du tampon audio ; 0 = désactivée.
        self._replay_max_bytes = replay_max_bytes
        self._replay_turn_bytes = replay_turn_bytes
        self._replay_sample_rate = replay_sample_rate  # taux du micro (PCM16 mono du navigateur)
        # Lexique propre au médecin (INNO-19.2) : épellations et corrections y sont proposées.
        self._practitioner_lexicon = practitioner_lexicon
        # Alertes de cohérence (INNO-19.3) : annoncées au récap, jamais appliquées.
        self._coherence = coherence

    def _metric_incr(self, name: str, value: int = 1) -> None:
        if self._metrics is not None:
            self._metrics.incr(name, value)

    def _metric_observe(self, name: str, value_ms: float) -> None:
        if self._metrics is not None:
            self._metrics.observe(name, value_ms)

    async def execute(
        self,
        conn: ClientConnection,
        agent: SpeechSession,
        form: FormDefinition,
        session: LiveSession,
        language: Language | None = None,
    ) -> None:
        state = FormState()
        transcript = self._transcript_factory()
        corrections: list[FieldCorrection] = []  # retenues par la correction finale
        turn_lock = asyncio.Lock()
        seq = {"n": 0}  # numéro croissant des form.updated de la session
        turns = {"n": 0}
        max_turns = max(self._max_turns, self._turns_per_field * len(form.fields))
        recap_stuck = {"n": 0}  # tours de récap consécutifs sans correction ni validation
        flags = {"finalized": False}
        done = asyncio.Event()
        # Phase du dialogue : « collecte » puis « recap » (récapitulatif + confirmation).
        phase = {"v": "collecte"}
        # Compteur de récaps/corrections (fait tourner les variantes d'amorce).
        recap_n = {"n": 0}
        langue = language or form.langue or Language.FR
        # Dernier partiel utilisateur « stable » (pour le déclenchement spéculatif).
        last_partial = {"text": ""}
        # Suivi de la prise de parole de l'agent (pour le barge-in) et timing endpoint.
        speaking = {"on": False, "interrupted": False}
        # L'audio part plus vite qu'il n'est joué : fin estimée de ce que le client a en file.
        # Sans elle, l'agent passait pour silencieux alors que le médecin l'entendait encore.
        playback = {"until": 0.0}

        async def play(pcm: bytes) -> None:
            debut = max(time.monotonic(), playback["until"])
            playback["until"] = debut + len(pcm) / (2 * TTS_SAMPLE_RATE)
            await conn.send_audio(pcm)

        def audible() -> bool:
            return bool(speaking["on"]) or time.monotonic() < playback["until"]

        # Compteur de trames micro « voisées » consécutives (VAD du barge-in).
        voiced = {"ms": 0.0}  # durée de voix continue pendant que l'agent est audible
        # Budget de latence du tour (LIVE-20.2) : fin de parole → transcript → texte → 1er son.
        timing = TurnTiming()
        # Panne du LLM (LIVE-12.5) : message de secours en cours, clôture à sa fin.
        # `started` : le message a commencé à être prononcé (une réplique déjà en file, ex. un
        # récap, se termine avant lui : sa fin de tour ne doit pas clore la session).
        # Clôture annoncée (GPU injoignable, plafond de tours) : message, puis finalisation.
        fallback: dict[str, object] = {
            "on": False, "text": "", "started": False, "deadline": None, "statut": "incomplet",
        }
        # File des questions (LIVE-17.1) : question en attente de réponse (`final` = déjà
        # reportée une fois) et prise de parole utilisateur (partiel en cours / voix récente).
        questions = QuestionQueue(self._max_questions)
        # Audio des tours, en mémoire seulement, pour la réécoute (INNO-19.1).
        audio = AudioBuffer(self._replay_max_bytes, self._replay_turn_bytes)
        asking: dict[str, object] = {"q": None, "final": False}
        user_voice = {"partial": False, "last": 0.0}
        # Mode discret (VOX-22.4) : le médecin parle avec le patient ; l'agent se tait,
        # le formulaire continue de se remplir à l'écran, la parole revient au récap.
        discret = {"on": False}
        # Fil de preuve (PROD-23.2) : horodatage de chaque tour utilisateur (mémoire seulement).
        session_t0 = time.monotonic()
        turn_at: dict[int, float] = {}
        publie: dict[str, FieldValue] = {}  # état à la dernière publication (webhook, sources)
        # Mode de session (PROD-23.1). Dictée : pas de conversation libre ni d'accusé, mais les
        # questions ciblées (champ manquant ou douteux) restent posées aux pauses.
        dictee = session.mode is SessionMode.DICTEE

        def conversation_off() -> bool:
            return discret["on"] or dictee

        def user_speaking() -> bool:
            recent = time.monotonic() - user_voice["last"] < self._speech_hold_s
            return bool(user_voice["partial"]) or recent

        # Sous-état « épellation » (LIVE-17.3) : `st` = SpellingState en cours, `q` = question
        # d'origine (pour « plus tard »), `n` = épellations lancées dans la session.
        spelling: dict[str, object] = {"st": None, "q": None, "final": False, "n": 0}
        champs = {f.name: f for f in form.fields}

        async def learn(term: str, champ: str, source: TermSource) -> None:
            """Propose 	erm au lexique du médecin ; jamais un terme d'identité du patient."""
            if self._practitioner_lexicon is None or not session.practitioner_id or not term:
                return
            try:
                await self._practitioner_lexicon.propose(
                    session.account_id, session.practitioner_id, term, source=source,
                    field=champs.get(champ), forbidden_values=identity_values(form, state.values),
                )
                self._metric_incr("practitioner_terms_proposed")
            except IdentityTermRefused:
                self._metric_incr("practitioner_terms_refused")  # identité du patient : refusé
            except Exception as exc:  # noqa: BLE001 — le lexique ne casse jamais le live
                logger.debug("Terme non proposé au lexique du médecin : %s", type(exc).__name__)

        def spelling_available() -> bool:
            return self._max_spellings > 0 and int(spelling["n"]) < self._max_spellings

        async def set_stt_spelling(on: bool, *, answering: bool = False) -> None:
            if isinstance(agent, SpellingModeSession):
                try:
                    await agent.set_spelling_mode(on, answering=answering)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Consigne d'épellation non transmise : %s", exc)

        async def drop_pending_reply() -> None:
            """Abandonne la réponse que l'agent prépare, si elle n'a pas commencé à parler :
            sinon le médecin entend deux questions à la suite."""
            if not speaking["on"] and isinstance(agent, InterruptibleSession):
                await agent.interrupt()

        async def enter_spelling(
            champ: str, q: PendingQuestion | None, prompt: str | None, final: bool = False
        ) -> None:
            spelling["st"], spelling["q"], spelling["final"] = SpellingState(champ), q, final
            spelling["n"] = int(spelling["n"]) + 1
            session.nb_epellations += 1  # métadonnée par session et par médecin
            self._metric_incr("spellings_started")
            phase["v"] = "epellation"  # le LLM agent se tait : l'orchestrateur pilote
            await drop_pending_reply()
            await push_context()
            await set_stt_spelling(True)
            await conn.send_json({"type": "spelling", "champ": champ, "etat": "debut"})
            if prompt:
                await say(prompt)

        async def leave_spelling() -> None:
            spelling["st"], spelling["q"] = None, None
            phase["v"] = "collecte"
            await set_stt_spelling(False)
            await push_context()

        async def process_spelling_turn(text: str) -> bool:
            """Un tour en épellation ; vrai quand l'épellation est terminée."""
            st: SpellingState = spelling["st"]  # type: ignore[assignment]
            label = champs[st.field].label if st.field in champs else st.field
            q = spelling["q"]
            if q is not None and st.candidate is None and st.attempts == 0 and is_later(text, langue):
                # « plus tard » : redemandée en fin de dictée (une seule fois).
                questions.defer(q, final=bool(spelling["final"]))
                self._metric_incr("questions_deferred")
                await leave_spelling()
                return True
            pas = spelling_step(st, text, langue)
            if pas.action == "readback":
                await conn.send_json(
                    {"type": "spelling", "champ": st.field, "etat": "relecture", "mot": pas.word}
                )
                await set_stt_spelling(True, answering=True)  # « oui » / « non » attendu
                await say(build_spell_readback(pas.word or "", langue))
                return False
            if pas.action == "retry":
                await set_stt_spelling(True)  # de nouveau des lettres
                await say(build_spell_retry(langue))
                return False
            questions.discard_field(st.field)
            if pas.action == "accept":
                f = champs.get(st.field)
                ancien = state.values.get(st.field)
                valeur = merge_spelled(
                    ancien.valeur if ancien else None, format_spelled(pas.word or "", f), f
                )
                state.values[st.field] = FieldValue(valeur, Confidence.CONFIANT, turns["n"])
                self._metric_incr("spellings_confirmed")
                await conn.send_json({"type": "form_state", "state": form_state_to_dict(state)})
                await emit_changes()
                await conn.send_json(
                    {"type": "spelling", "champ": st.field, "etat": "confirme", "mot": valeur}
                )
                await leave_spelling()
                await learn(valeur, st.field, TermSource.EPELLATION)
                return True
            # Deux essais refusés : le champ reste incertain.
            self._metric_incr("spellings_abandoned")
            await conn.send_json({"type": "spelling", "champ": st.field, "etat": "abandon"})
            await leave_spelling()
            await say(build_spell_giveup(label, langue))
            return True

        async def maybe_ask() -> bool:
            """Pose UNE question à la pause : jamais pendant que l'utilisateur parle."""
            if not questions.enabled or done.is_set() or fallback["on"] or discret["on"]:
                return False
            if phase["v"] != "collecte" or asking["q"] is not None or user_speaking():
                return False
            q, final = questions.pop_ready(), False
            if q is None and dictation_over(form, state, questions):
                q, final = questions.pop_deferred(), True  # fin de dictée : questions reportées
            if q is None:
                return False
            if q.kind == "epellation" and q.field:
                if spelling_available() or final:
                    await conn.send_json(
                        {"type": "agent_question", "champ": q.field, "kind": q.kind, "text": q.text}
                    )
                    self._metric_incr("agent_questions")
                    await enter_spelling(q.field, q, q.text, final)
                    return True
                q = uncertain_question(form, q.field, langue)  # plafond atteint : question simple
            asking["q"], asking["final"] = q, final
            if q.kind == "confirmation":
                await drop_pending_reply()
            self._metric_incr("agent_questions")
            await conn.send_json(
                {"type": "agent_question", "champ": q.field, "kind": q.kind, "text": q.text}
            )
            await say(q.text)
            return True

        def spell_or_ask(nom: str) -> None:
            f = champs.get(nom)
            if self._max_spellings > 0 and f is not None and is_spellable(f):
                # Nom, médicament, diagnostic incertain : on fait épeler (LIVE-17.3).
                questions.add(PendingQuestion(
                    key=f"epeler:{nom}", text=build_spell_request(f.label, langue),
                    field=nom, kind="epellation",
                ))
            else:
                questions.add(uncertain_question(form, nom, langue))

        async def refuse_name(nom: str) -> bool:
            """Nom relu et refusé : incertain, puis épelé. Vrai si l'épellation commence."""
            fv = state.values.get(nom)
            if fv is not None:
                state.values[nom] = replace(fv, confiance=Confidence.INCERTAIN)
                await conn.send_json({"type": "form_state", "state": form_state_to_dict(state)})
                await emit_changes()
            if not spelling_available():
                questions.add(uncertain_question(form, nom, langue))
                return False
            f = champs.get(nom)
            await enter_spelling(nom, None, build_spell_request(f.label if f else nom, langue))
            return True

        def lexicon_check(nom: str, fv: FieldValue) -> str | None:
            """Valeur confrontée au lexique (LEX-18.2) : « exact », « propose », « inconnu »
            ou None (champ non concerné). Met en file la proposition ou l'épellation."""
            f = champs.get(nom)
            if self._lexicon is None or f is None or not is_spellable(f):
                return None
            if not isinstance(fv.valeur, str) or not fv.valeur.strip():
                return None
            domaines = [d for d in field_domains(f) if d in _DOMAINES_PHONETIQUES]
            if not domaines:
                return None
            if domaines == ["noms"] and self._lexicon.knows_all_words(fv.valeur, domaines):
                return "exact"  # « Kouassi Yao » : nom et prénom connus
            match = self._lexicon.suggest(fv.valeur, domaines)
            if match is not None and match.exact:
                return "exact"
            if match is not None:
                questions.discard_field(nom)
                questions.add(PendingQuestion(
                    key=f"proposer:{nom}:{match.term.casefold()}",
                    text=build_proposal(match.term, langue),
                    field=nom, kind="proposition", value=match.term,
                ))
                return "propose"
            # Hors lexique et sans voisin phonétique : épellation, sauf pour un nom propre
            # dicté avec assurance (les noms forment un ensemble ouvert) : relu et confirmé.
            if fv.confiance is Confidence.INCERTAIN or domaines != ["noms"]:
                questions.discard_field(nom)
                spell_or_ask(nom)
                return "inconnu"
            # Relu avec ses lettres : « Nyamien » et « Gnamien » s'entendent pareil.
            questions.discard_field(nom)
            questions.add(PendingQuestion(
                key=f"confirmer:{nom}:{fv.valeur.casefold()}",
                text=build_spell_readback(fv.valeur.strip(), langue),
                field=nom, kind="confirmation", value=fv.valeur,
            ))
            return "confirmer"

        def queue_questions(avant: dict) -> None:
            """Champs incertains ou hors lexique → question ; champs confiants → retirées."""
            if not questions.enabled:
                return
            for nom, fv in state.values.items():
                ancien = avant.get(nom)
                change = ancien is None or (ancien.valeur, ancien.confiance) != (
                    fv.valeur, fv.confiance
                )
                verdict = lexicon_check(nom, fv) if change else None
                if verdict in ("propose", "inconnu", "confirmer") or not change:
                    continue  # inchangé : sa question en attente reste à poser
                if fv.confiance is Confidence.CONFIANT:
                    questions.discard_field(nom)
                else:
                    spell_or_ask(nom)

        async def publish_finished(statut: str) -> None:
            """session.completed / session.incomplete vers la plateforme (INT-16.4)."""
            if self._events is None:
                return
            try:
                await self._events.session_finished(
                    session.id, session.account_id, form.form_id, statut,
                    form_state_to_dict(state), corrections_to_dicts(corrections),
                    sandbox=session.sandbox,
                )
            except Exception as exc:  # noqa: BLE001 — un webhook ne casse jamais le live
                logger.warning("Webhook de fin de session non publié : %s", exc)

        def field_source(fv: FieldValue) -> dict | None:
            """Phrase du médecin d'où vient la valeur, et son moment (s depuis l'ouverture)."""
            tour = fv.source_turn
            if tour is None:
                return None
            phrase = transcript.user_text_of_turn(tour)
            if not phrase:
                return None
            return {"phrase": phrase, "t": turn_at.get(tour), "tour": tour}

        async def emit_changes() -> None:
            """Champs ajoutés ou modifiés depuis la dernière publication : leur source vers le
            client (`field_source`, PROD-23.2) et le webhook form.updated (`seq` croissant).

            La source est la phrase du médecin et son moment dans la session, jamais l'audio
            (règle « Données de santé ») : l'audio ne sert qu'à la réécoute, en mémoire."""
            modifies = {
                nom: fv
                for nom, fv in state.values.items()
                if nom not in publie
                or (publie[nom].valeur, publie[nom].confiance) != (fv.valeur, fv.confiance)
            }
            publie.clear()
            publie.update(state.values)
            if not modifies:
                return
            sources = {nom: field_source(fv) for nom, fv in modifies.items()}
            sources = {nom: s for nom, s in sources.items() if s is not None}
            if sources:
                await conn.send_json({"type": "field_source", "champs": sources})
            if self._events is None:
                return
            changes = {
                nom: {"valeur": fv.valeur, "confiance": fv.confiance.value, "source": sources.get(nom)}
                for nom, fv in modifies.items()
            }
            seq["n"] += 1
            try:
                await self._events.form_updated(
                    session.id, session.account_id, form.form_id, changes, seq["n"],
                    sandbox=session.sandbox,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Webhook form.updated non publié : %s", exc)

        annoncees: list[CoherenceAlert] = []  # alertes dites au récapitulatif

        async def check_alerts() -> list[CoherenceAlert]:
            if self._coherence is None:
                return []
            try:
                return await self._coherence.check(form, state)
            except Exception as exc:  # noqa: BLE001 — une alerte ne bloque jamais le récap
                logger.warning("Vérification de cohérence impossible : %s", type(exc).__name__)
                return []

        async def new_alerts() -> list[CoherenceAlert]:
            """Alertes pas encore annoncées ; elles rejoignent la liste des annoncées."""
            connues = {a.key for a in annoncees}
            nouvelles = [a for a in await check_alerts() if a.key not in connues]
            annoncees.extend(nouvelles)
            if nouvelles:
                self._metric_incr("coherence_alerts", len(nouvelles))
            return nouvelles

        async def finaliser(statut: str) -> None:
            """Sauvegarde + `final` (idempotent : une seule finalisation par session)."""
            if flags["finalized"]:
                return
            flags["finalized"] = True
            session.statut = {
                "termine": SessionStatus.COMPLETED, "non_valide": SessionStatus.UNVALIDATED,
            }.get(statut, SessionStatus.CLOSED)
            self._metric_incr(
                "sessions_completed" if statut == "termine" else "sessions_incomplete"
            )
            alertes = reconcile(annoncees, await check_alerts()) if self._coherence else []
            await self._finaliser(conn, state, session, statut, corrections, alertes)
            audio.clear()  # session finalisée : plus rien à réécouter
            await publish_finished(statut)

        async def say(text: str) -> None:
            """Fait prononcer un texte imposé (récap…) ; repli transcript JSON sans TTS."""
            if isinstance(agent, SpeakDirectSession):
                await agent.say(text)
            else:
                await conn.send_json(
                    {"type": "transcript", "speaker": "agent", "text": text, "final": True}
                )

        async def push_context() -> None:
            """Pousse l'état du formulaire au LLM agent (message système glissant)."""
            if isinstance(agent, ContextAwareSession):
                # En mode discret ou en dictée, une phase autre que « collecte » coupe
                # l'auto-réponse (conversation libre) de l'agent.
                vue = phase["v"]
                if vue == "collecte" and discret["on"]:
                    vue = "discret"
                elif vue == "collecte" and dictee:
                    vue = "dictee"
                await agent.update_context(build_dialogue_context(form, state, langue), phase=vue)

        async def set_discreet(on: bool, reason: str) -> None:
            if discret["on"] == on:
                return
            discret["on"] = on
            if on:
                self._metric_incr("discreet_mode")
            logger.info("Mode discret %s (%s)", "activé" if on else "levé", reason)
            await push_context()
            await conn.send_json({"type": "discreet", "on": on, "reason": reason})

        async def process_recap_turn(text: str, *, relance: bool = True) -> str:
            """Tour utilisateur en phase récap : correction OU validation vocale.

            Renvoie « correction », « valide » ou « autre » (ni l'un ni l'autre).
            `relance=False` : pas de relance sur « autre » (la clôture va être annoncée).

            On extrait d'abord (`allow_overwrite=True` : une correction peut écraser un
            champ confiant). Si l'état a changé, c'est une correction — le « oui » d'un
            « oui, mais… » n'est jamais pris pour une validation. Sinon seulement, on
            classe l'intention (confirme / infirme / autre).
            """
            nonlocal state
            avant = dict(state.values)
            state = await self._extractor.update(text, form, state, allow_overwrite=True)
            tag_source_turn(avant, state, turns["n"])
            # Seules la valeur et la confiance comptent : un champ recréé à l'identique par
            # l'extracteur n'est pas une correction.
            changed = {
                nom: fv
                for nom, fv in state.values.items()
                if (avant.get(nom) is None)
                or (avant[nom].valeur, avant[nom].confiance) != (fv.valeur, fv.confiance)
            }
            if changed:
                await conn.send_json(
                    {"type": "form_state", "state": form_state_to_dict(state)}
                )
                await emit_changes()
                recap_n["n"] += 1
                await push_context()
                ack = build_correction_ack(changed, form, langue, before=avant)
                nouvelles = await new_alerts()  # la correction peut en faire apparaître
                if nouvelles:
                    await conn.send_json({"type": "coherence_alerts",
                                          "alerts": [a.to_dict() for a in nouvelles]})
                    ack = f"{ack} {build_alerts_notice(nouvelles, langue)}"
                await say(ack)
                return "correction"
            intent = detect_intent(text, langue)
            if intent == "confirme":
                await finaliser("termine")
                done.set()
                return "valide"
            if relance:
                await say(
                    build_clarification_request(langue) if intent == "infirme"
                    else build_confirmation_reprompt(langue)
                )
            return "autre"

        async def run_correction() -> list[FieldCorrection]:
            """Phase « correction » (LIVE-15.2) : relecture de toute la dictée avant le récap.

            Le correcteur propose ; `apply_corrections` décide (un champ confiant n'est
            modifié que si la dictée le contredit). Échec du correcteur = récap sans correction.
            """
            nonlocal state
            if self._corrector is None:
                return []
            phase["v"] = "correction"
            self._metric_incr("corrections_started")
            await push_context()
            await say(build_correction_wait(langue))
            debut = time.perf_counter()
            try:
                proposals = await self._corrector.propose(transcript.as_text(), form, state)
            except Exception as exc:  # noqa: BLE001 — la correction ne doit pas casser le live
                logger.warning("Correction finale impossible : %s", exc)
                proposals = []
            self._metric_observe("correction_latency_ms", (time.perf_counter() - debut) * 1000)
            state, retenues = apply_corrections(form, state, proposals, transcript.as_text())
            if retenues:
                corrections.extend(retenues)
                session.nb_corrections += len(retenues)
                self._metric_incr("fields_corrected", len(retenues))
                for c in retenues:  # orthographe rectifiée : candidate au lexique du médecin
                    if c.type == "lexique" and isinstance(c.nouvelle, str):
                        await learn(c.nouvelle, c.champ, TermSource.CORRECTION)
                await conn.send_json({"type": "form_state", "state": form_state_to_dict(state)})
                await emit_changes()  # la plateforme reçoit les valeurs corrigées
            return retenues

        async def send_replay(champ: str) -> None:
            """`replay_request {champ}` → `replay_audio` : l'audio du tour d'où vient la valeur."""
            fv = state.values.get(champ)
            tour = fv.source_turn if fv is not None else None
            pcm = audio.get(tour)
            self._metric_incr("replays_requested")
            await conn.send_json({
                "type": "replay_audio", "champ": champ, "turn": tour,
                "available": pcm is not None, "sample_rate": self._replay_sample_rate,
                "audio": base64.b64encode(pcm).decode("ascii") if pcm else None,
            })

        def count_user_turn(text: str) -> None:
            """Nouveau tour utilisateur : compteur, dictée, et audio du tour mis de côté."""
            turns["n"] += 1
            self._metric_incr("user_turns")
            transcript.add(turns["n"], "user", text)
            audio.seal(turns["n"])  # réécoute (INNO-19.1) : aligné sur `source_turn`
            # Fil de preuve (PROD-23.2) : moment du tour, en secondes depuis l'ouverture.
            turn_at[turns["n"]] = round(time.monotonic() - session_t0, 1)

        async def process_user(
            text: str, *, count_turn: bool = True, doubtful: bool = False
        ) -> None:
            """Sérialise les tours (voix et texte arrivent par deux boucles concurrentes)."""
            async with turn_lock:
                await _process_user(text, count_turn=count_turn, doubtful=doubtful)

        async def _process_user(
            text: str, *, count_turn: bool = True, doubtful: bool = False
        ) -> None:
            """Extrait, émet `form_state`, fait avancer la machine à états.

            `count_turn=False` pour une passe **spéculative** (sur partiel stable) : on
            n'incrémente pas le compteur de tours ; le final ré-extrait (fusion idempotente).
            Une passe spéculative ne change JAMAIS de phase (le final referait le même tour).
            """
            nonlocal state
            # Texte vide = pas un tour (un barge-in sans transcription ne coûte rien) ;
            # clôture annoncée en cours : plus aucun tour n'est traité.
            if done.is_set() or fallback["on"] or not text.strip():
                return
            if phase["v"] == "recap":
                if not count_turn:
                    return  # pas de spéculatif en phase récap
                count_user_turn(text)
                dernier = recap_stuck["n"] + 1 >= self._max_recap_turns
                issue = await process_recap_turn(text, relance=not dernier)
                # Le plafond global ne s'applique pas ici : seule une suite de tours sans
                # correction ni validation (dialogue bloqué) clôt, et toujours en l'annonçant.
                recap_stuck["n"] = recap_stuck["n"] + 1 if issue == "autre" else 0
                if not done.is_set() and recap_stuck["n"] >= self._max_recap_turns:
                    await announce_and_close(
                        build_turn_limit_notice(langue, complete=True), "non_valide",
                        f"{recap_stuck['n']} tours de récapitulatif sans validation",
                    )
                return
            if phase["v"] == "epellation":
                if not count_turn:
                    return  # les lettres ne passent pas par l'extracteur
                count_user_turn(text)
                if await process_spelling_turn(text):
                    await advance()
                elif turns["n"] >= max_turns:
                    await leave_spelling()
                    await announce_and_close(
                        build_turn_limit_notice(langue, complete=False), "incomplet",
                        f"plafond de {max_turns} tours atteint pendant une épellation",
                    )
                return
            reporte = False
            question_champ: str | None = None
            relu: PendingQuestion | None = None  # nom relu, non confirmé par ce tour
            relu_final, relu_refuse = False, False
            if count_turn:
                count_user_turn(text)
                if asking["q"] is not None:  # réponse à la question posée à la pause
                    q, final = asking["q"], bool(asking["final"])
                    question_champ = q.field
                    asking["q"] = None
                    if is_later(text, langue):
                        questions.defer(q, final=final)
                        self._metric_incr("questions_deferred")
                        reporte = True  # « plus tard » : rien à extraire
                    elif q.kind == "proposition" and q.field and q.value:
                        intention = detect_intent(text, langue)
                        if intention == "confirme":  # « Vous voulez dire amoxicilline ? — Oui »
                            avant = dict(state.values)
                            state.values[q.field] = FieldValue(
                                q.value, Confidence.CONFIANT, turns["n"]
                            )
                            questions.discard_field(q.field)
                            self._metric_incr("proposals_accepted")
                            await conn.send_json(
                                {"type": "form_state", "state": form_state_to_dict(state)}
                            )
                            await emit_changes()
                            reporte = True
                        elif intention == "infirme" and len(text.split()) <= 3:
                            self._metric_incr("proposals_refused")
                            if spelling_available():  # « Non » tout court : on fait épeler
                                f = champs.get(q.field)
                                await enter_spelling(
                                    q.field, None,
                                    build_spell_request(f.label if f else q.field, langue),
                                )
                                return
                    elif q.kind == "confirmation" and q.field and q.value:
                        reponse = detect_value_answer(text, langue)
                        if reponse == "confirme":
                            self._metric_incr("names_confirmed")
                            # « Oui, il a 45 ans » : la suite est de la dictée, à extraire.
                            reporte = len(text.split()) <= 4
                        else:
                            relu, relu_final, relu_refuse = q, final, reponse == "infirme"
                            if relu_refuse:
                                self._metric_incr("names_refused")
                                if len(text.split()) <= 3 and await refuse_name(q.field):
                                    return
                if not reporte and spelling_available() and wants_to_spell(text, langue):
                    champ = target_field(form, state, text, question_champ)
                    if champ is not None:  # « je vais épeler… » : sous-état épellation
                        reste = strip_spell_trigger(text, langue)
                        lettres = assemble_spelling(reste, langue)
                        await enter_spelling(champ, None, None)
                        if lettres.ok and len(lettres.letters) > 1:
                            await process_spelling_turn(reste)  # lettres dites dans la foulée
                        else:
                            await say(build_spell_listen(langue))
                        return
            if not reporte:
                debut = time.perf_counter()
                avant = dict(state.values)
                # « Non, c'est Gnamien » : la réponse à une relecture peut corriger le nom.
                state = (
                    await self._extractor.update(text, form, state, allow_overwrite=True)
                    if relu is not None
                    else await self._extractor.update(text, form, state)
                )
                # Une passe spéculative anticipe le tour à venir (le final le refera).
                tag_source_turn(avant, state, turns["n"] if count_turn else turns["n"] + 1)
                if doubtful and count_turn:
                    # Transcription suspecte (lexique récité, voix de l'agent mêlée) : ce
                    # qu'elle apporte n'est jamais « confiant » ; le médecin le confirmera.
                    for nom, fv in list(state.values.items()):
                        if fv.source_turn == turns["n"] and fv.confiance is Confidence.CONFIANT:
                            state.values[nom] = replace(fv, confiance=Confidence.INCERTAIN)
                await conn.send_json({"type": "form_state", "state": form_state_to_dict(state)})
                # Dernier état publié, et non `avant` : une passe spéculative a pu déjà
                # remplir le champ, sa question serait alors oubliée.
                publie_avant = dict(publie)
                if count_turn:  # spéculatif : source et webhook attendent le tour final
                    await emit_changes()
                self._metric_observe(
                    "form_state_latency_ms", (time.perf_counter() - debut) * 1000
                )
                if count_turn:
                    queue_questions(publie_avant)
                if relu is not None and relu.field:
                    fv = state.values.get(relu.field)
                    if fv is not None and fv.valeur == relu.value:  # nom inchangé
                        if relu_refuse:
                            if await refuse_name(relu.field):
                                return
                        else:  # le médecin a continué sa dictée : redemandé à la fin
                            questions.defer(relu, final=relu_final)
            if not count_turn:
                await push_context()  # passe spéculative : jamais de changement de phase
                return
            await advance()

        async def advance() -> None:
            """Après un tour : questions de fin de dictée, puis correction + récap, ou plafond."""
            if discret["on"] and is_complete(form, state):
                await set_discreet(False, "recap")  # l'agent reprend la parole
            fin_de_dictee = (is_complete(form, state) and questions.has_ready()) or (
                questions.has_deferred() and dictation_over(form, state, questions)
            )
            if fin_de_dictee and turns["n"] < max_turns:
                # Fin de dictée : les questions en attente passent avant la correction.
                await push_context()
                await maybe_ask()
                return
            if is_complete(form, state):
                # Tous les champs requis sont confiants : on ne clôt PLUS — relecture finale
                # (correction), puis récapitulatif validé vocalement par l'utilisateur.
                retenues = await run_correction()
                phase["v"] = "recap"
                self._metric_incr("recaps_started")
                await push_context()
                alertes = await new_alerts()
                recap = build_recap(
                    form, state, langue, variant=recap_n["n"], corrections=retenues,
                    alerts_notice=build_alerts_notice(alertes, langue),
                )
                await conn.send_json(
                    {
                        "type": "awaiting_confirmation",
                        "recap": recap,
                        "corrections": corrections_to_dicts(retenues),
                        "alerts": [a.to_dict() for a in alertes],
                    }
                )
                await say(recap)
            elif turns["n"] >= max_turns:
                await announce_and_close(
                    build_turn_limit_notice(langue, complete=False), "incomplet",
                    f"plafond de {max_turns} tours atteint, formulaire incomplet",
                )
            else:
                await push_context()
                await maybe_ask()

        async def on_endpoint() -> None:
            """Fin de parole détectée : backchannel immédiat + extraction spéculative."""
            timing.endpoint()
            if self._backchannel_on and not conversation_off():
                await conn.send_json({"type": "backchannel", "text": self._backchannel_text})
                self._metric_observe("backchannel_latency_ms", 0.0)
                self._metric_incr("backchannel")
            if self._speculative and last_partial["text"].strip():
                await process_user(last_partial["text"], count_turn=False)

        async def close_after_fallback() -> None:
            """Fin du message de clôture (ou délai dépassé) → finalisation annoncée."""
            await finaliser(str(fallback["statut"]))
            done.set()

        async def announce_and_close(text: str, statut: str, raison: str) -> None:
            """Clôture automatique, jamais muette : l'agent l'annonce, puis on finalise.

            Le message est prononcé sans LLM (Piper). On attend sa fin (`AgentTurnEnd`),
            bornée par `fallback_timeout_s`, avant de clore. Plus aucun tour n'est traité
            entre-temps. La raison est écrite dans les journaux.
            """
            if fallback["on"]:
                return
            fallback["on"] = True
            fallback["statut"] = statut
            logger.info("Session %s : clôture automatique (%s) → %s", session.id, raison, statut)
            if not isinstance(agent, SpeakDirectSession):
                await say(text)  # repli transcript JSON : rien à attendre
                await close_after_fallback()
                return
            speaking["interrupted"] = False  # le message de clôture doit être entendu
            fallback["text"] = text
            await say(text)

            async def deadline() -> None:
                await asyncio.sleep(self._fallback_timeout_s)
                await close_after_fallback()

            fallback["deadline"] = asyncio.create_task(deadline())

        async def on_llm_unavailable(ev: SpeechError) -> None:
            """GPU injoignable : prévenir à voix haute, puis clore en « incomplet »."""
            if fallback["on"]:
                return
            self._metric_incr("llm_unavailable_total")
            logger.warning("Session %s : LLM indisponible (%s)", session.id, ev.message)
            await conn.send_json(
                {"type": "error", "code": LLM_UNAVAILABLE, "message": "Service indisponible."}
            )
            if not isinstance(agent, SpeakDirectSession):
                fallback["on"], fallback["statut"] = True, "incomplet"
                await close_after_fallback()  # sans voix : pas de message à prononcer
                return
            await announce_and_close(
                build_service_unavailable(langue), "incomplet", "LLM indisponible"
            )

        async def from_client() -> None:
            while not done.is_set():
                msg = await conn.receive()
                if isinstance(msg, Closed):
                    done.set()
                    return
                if isinstance(msg, AudioFrame):
                    audio.append(msg.data)
                    if questions.enabled and _rms_pcm16(msg.data) >= self._question_voice_rms:
                        user_voice["last"] = time.monotonic()  # pas de question pendant la parole
                    # Barge-in VAD (LIVE-7.4) : le micro streame en continu (silence compris),
                    # donc on ne coupe PAS sur une trame brute — sinon l'agent est interrompu
                    # dès son premier mot. On exige une durée de trames « voisées » (énergie >
                    # seuil) CONSÉCUTIVES = vraie reprise de parole. L'annulation d'écho côté navigateur
                    # évite que la voix de l'agent captée par le micro déclenche un faux barge-in.
                    # Pas de barge-in pendant un message de clôture : il doit être entendu.
                    if self._barge_in and audible() and not fallback["on"]:
                        if _rms_pcm16(msg.data) >= self._barge_in_rms:
                            voiced["ms"] += len(msg.data) / (2 * self._replay_sample_rate) * 1000
                        else:
                            voiced["ms"] = 0.0
                        if voiced["ms"] >= self._barge_in_min_ms:
                            voiced["ms"] = 0.0
                            en_cours = bool(speaking["on"])
                            # Réplique déjà envoyée en entier : le client vide sa file, mais rien
                            # n'est à supprimer ici (la réponse suivante serait muette).
                            speaking["interrupted"] = en_cours
                            speaking["on"] = False
                            playback["until"] = 0.0
                            self._metric_incr("barge_in")
                            logger.info("Barge-in : parole détectée (VAD) → coupure de l'agent")
                            await conn.send_json({"type": "interrupted"})
                            if en_cours and isinstance(agent, InterruptibleSession):
                                # VOX-22.1 : la réplique coupée n'est plus générée ni
                                # synthétisée ; la réponse au médecin ne l'attend pas.
                                await agent.interrupt()
                    else:
                        voiced["ms"] = 0.0
                    await agent.send_audio(msg.data)
                elif isinstance(msg, Control):
                    type_ = msg.payload.get("type")
                    if type_ == "end_turn":
                        await on_endpoint()
                        await agent.end_user_turn()
                    elif type_ == "user_text":  # tour de parole tapé (test/dev)
                        texte = msg.payload.get("text", "")
                        timing.user_final()
                        await conn.send_json(
                            {"type": "transcript", "speaker": "user", "text": texte, "final": True}
                        )
                        phase_avant = phase["v"]
                        await process_user(texte)
                        if done.is_set():
                            return
                        # Agent conversationnel texte (dev) : il répond à la réplique tapée.
                        # Sa réponse arrive de façon asynchrone via la boucle `from_agent`.
                        # Hors collecte (récap, épellation — y compris le tour qui y entre ou
                        # en sort), l'orchestrateur pilote le dialogue : pas d'auto-réponse LLM.
                        if (
                            phase_avant == "collecte"
                            and phase["v"] == "collecte"
                            and not conversation_off()
                            and isinstance(agent, TextDrivenSession)
                        ):
                            await agent.send_user_text(texte)
                    elif type_ == "discreet":
                        await set_discreet(bool(msg.payload.get("on")), "manuel")
                    elif type_ == "replay_request":
                        await send_replay(str(msg.payload.get("champ", "")))
                    elif type_ == "stop":
                        done.set()
                        return

        async def from_agent() -> None:
            async for ev in agent.events():
                if done.is_set():
                    return
                if isinstance(ev, AudioChunk):
                    if speaking["interrupted"]:
                        continue  # audio agent supprimé jusqu'à la fin du tour (barge-in)
                    speaking["on"] = True
                    budget = timing.first_audio()
                    if budget is not None:
                        if budget["total_ms"] is not None:
                            self._metric_observe("endpoint_to_first_audio_ms", budget["total_ms"])
                        logger.info("Latence du tour : %s", budget)
                        await conn.send_json({"type": "metrics", **budget})
                    await play(ev.data)
                elif isinstance(ev, Transcript):
                    if self._log_transcripts and (ev.is_final or ev.speaker == "agent"):
                        logger.info(
                            "[dev] tour %d %s%s : %r", turns["n"], ev.speaker,
                            " (pendant que l'agent parle)" if ev.speaker == "user" and audible()
                            else "", ev.text,
                        )
                    await conn.send_json(
                        {"type": "transcript", "speaker": ev.speaker, "text": ev.text, "final": ev.is_final}
                    )
                    if (
                        fallback["on"]
                        and ev.speaker == "agent"
                        and ev.text.strip()
                        and ev.text.strip() in fallback["text"]
                    ):
                        fallback["started"] = True  # phrase du message de secours (segmenté)
                    if ev.speaker == "agent" and ev.text.strip():
                        timing.agent_text()
                    if ev.speaker == "user" and ev.is_final and ev.text.strip():
                        timing.user_final()
                    if ev.speaker == "agent" and not fallback["on"]:
                        # Questions de l'agent gardées : la correction finale lit la dictée
                        # en contexte (« Quel âge ? — 45 »).
                        transcript.add(turns["n"], "agent", ev.text)
                    if ev.speaker == "user":
                        if fallback["on"]:
                            continue  # session en cours de clôture : plus de tour utilisateur
                        user_voice["partial"] = not ev.is_final
                        if ev.is_final and ev.text.strip():
                            last_partial["text"] = ""
                            await process_user(ev.text, doubtful=ev.doubtful)
                            if done.is_set():
                                return
                        elif ev.stable and ev.text.strip():
                            last_partial["text"] = ev.text  # mémorisé pour le spéculatif
                elif isinstance(ev, SpeechEndpoint):
                    user_voice["partial"] = False
                    await on_endpoint()
                    if done.is_set():
                        return
                elif isinstance(ev, Backchannel):
                    await conn.send_json({"type": "backchannel", "text": ev.text})
                    if ev.audio:
                        await play(ev.audio)
                elif isinstance(ev, SpeechError):
                    if ev.code == LLM_UNAVAILABLE:
                        await on_llm_unavailable(ev)
                        if done.is_set():
                            return
                        continue
                    # SEC-25.3 : le message brut (URL du modèle, exception) reste dans les journaux.
                    logger.error("Session %s : agent vocal en erreur (%s)", session.id, ev.message)
                    await conn.send_json({
                        "type": "error",
                        "message": "L'assistant vocal a rencontré une erreur : session interrompue.",
                    })
                    done.set()
                    return
                elif isinstance(ev, AgentTurnEnd):
                    speaking["on"] = False
                    speaking["interrupted"] = False
                    if fallback["started"]:  # message de secours prononcé : on clôt
                        await close_after_fallback()
                        return

        if session.mode is SessionMode.AMBIANT:
            # Ambiant : l'agent écoute la consultation en silence ; il parle au récap.
            await set_discreet(True, "ambiant")
        elif dictee:
            await push_context()  # l'agent sait dès le 1er tour qu'il ne converse pas
        t_in = asyncio.create_task(from_client())
        t_out = asyncio.create_task(from_agent())
        # `done` posé par n'importe qui (ex. délai du message de secours) termine la session.
        t_done = asyncio.create_task(done.wait())
        try:
            await asyncio.wait({t_in, t_out, t_done}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            taches = [t_in, t_out, t_done]
            if isinstance(fallback["deadline"], asyncio.Task):
                taches.append(fallback["deadline"])
            for t in taches:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*taches, return_exceptions=True)
            # Finalisation de secours : `stop`/déconnexion PENDANT le récap — le
            # formulaire est complet, on le garde, mais en « non_valide » : le médecin n'a
            # pas dit « c'est bon », il ne doit jamais passer pour un dossier validé.
            if phase["v"] == "recap" and not flags["finalized"]:
                logger.info(
                    "Session %s : arrêt ou déconnexion pendant le récapitulatif → non_valide",
                    session.id,
                )
                try:
                    await finaliser("non_valide")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Finalisation de secours impossible (%s)", exc)
            if not flags["finalized"]:
                # Arrêt ou déconnexion en collecte : la plateforme est prévenue (incomplet).
                await publish_finished("incomplet")
            transcript.clear()  # donnée de santé : rien ne survit à la session
            audio.clear()
            if not flags["finalized"]:
                session.statut = SessionStatus.CLOSED
            await self._cloturer(conn, agent, session)

    async def _finaliser(
        self,
        conn: ClientConnection,
        state: FormState,
        session: LiveSession,
        statut: str,
        corrections: list[FieldCorrection] | None = None,
        alerts: list[CoherenceAlert] | None = None,
    ) -> None:
        payload = form_state_to_dict(state)
        liste = corrections_to_dicts(corrections or [])
        alertes = [a.to_dict() for a in alerts or []]
        await self._results.save(
            session.id,
            {"statut": statut, "formulaire": payload, "corrections": liste, "alerts": alertes},
        )
        try:
            await conn.send_json(
                {"type": "final", "statut": statut, "form": payload, "corrections": liste,
                 "alerts": alertes}
            )
        except Exception as exc:  # noqa: BLE001 — connexion déjà perdue : le webhook doit partir
            logger.warning("Message final non remis : %s", type(exc).__name__)

    async def _cloturer(self, conn, agent, session: LiveSession) -> None:
        try:
            await agent.close()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Fermeture agent : %s", exc)
        try:
            await conn.close()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Fermeture connexion : %s", exc)
        try:
            await self._sessions.update(session)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Maj statut session %s impossible : %s", session.id, exc)
