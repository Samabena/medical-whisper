"""LIVE-7.2 — relais full-duplex : audio bidirectionnel, transcript, form_state, final."""

from __future__ import annotations

import asyncio

from app.application.live.connection import AudioFrame, ClientMessage, Closed, Control
from app.application.live.orchestrator import RunLiveDialogue
from app.domain.entities import (
    FieldValue,
    FormDefinition,
    FormField,
    FormState,
    LiveSession,
)
from app.domain.value_objects import Confidence, FieldType, SessionStatus
from app.infrastructure.observability.metrics import InMemoryMetrics
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.stub_agent import ScriptedTurn, StubSpeechAgent
from tests.fakes import InMemorySessionRepo


class FakeConnection:
    def __init__(self, inbound: list[ClientMessage]) -> None:
        self._in: asyncio.Queue[ClientMessage] = asyncio.Queue()
        for m in inbound:
            self._in.put_nowait(m)
        self.sent_json: list[dict] = []
        self.sent_audio: list[bytes] = []
        self.closed = False

    async def receive(self) -> ClientMessage:
        return await self._in.get()

    async def send_audio(self, data: bytes) -> None:
        self.sent_audio.append(data)

    async def send_json(self, msg: dict) -> None:
        self.sent_json.append(msg)

    async def close(self, code: int = 1000) -> None:
        self.closed = True


class FakeExtractor:
    """Remplit `nom` dès que le transcript mentionne « Martin »."""

    async def update(
        self,
        transcript: str,
        form: FormDefinition,
        partiel: FormState,
        *,
        allow_overwrite: bool = False,
    ) -> FormState:
        if "Martin" in transcript:
            partiel.values["nom"] = FieldValue("Martin", Confidence.CONFIANT)
        return partiel


async def test_dialogue_complet_jusqu_au_final():
    """Complétion → récap + attente de VALIDATION VOCALE → final « termine »."""
    form = FormDefinition(
        account_id=1,
        form_id="consult",
        titre="Consultation",
        fields=[FormField("nom", "Nom", FieldType.STRING, required=True)],
    )
    session = LiveSession(account_id=1, form_id="consult")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    results = InMemorySessionResultStore()

    agent = StubSpeechAgent(
        script=[
            ScriptedTurn("Le patient s'appelle Martin", "Merci"),
            ScriptedTurn("oui c'est bon", "Parfait"),  # validation vocale de l'utilisateur
        ]
    )
    agent_session = await agent.open(persona="p", voice="v", language=form_langue())

    conn = FakeConnection(
        [
            AudioFrame(b"\x01\x02"),
            Control({"type": "end_turn"}),
            Control({"type": "end_turn"}),
        ]
    )

    metrics = InMemoryMetrics()
    uc = RunLiveDialogue(FakeExtractor(), results, sessions, metrics=metrics)
    await asyncio.wait_for(uc.execute(conn, agent_session, form, session), timeout=5)

    # Audio relayé dans les deux sens.
    assert agent_session.received_frames == [b"\x01\x02"]   # client → agent
    assert len(conn.sent_audio) >= 1                          # agent → client

    types = [m["type"] for m in conn.sent_json]
    assert "transcript" in types
    assert "form_state" in types
    # La complétion ne clôt plus : le récapitulatif est annoncé au client…
    attente = next(m for m in conn.sent_json if m["type"] == "awaiting_confirmation")
    assert "Martin" in attente["recap"]
    # …et le final n'arrive qu'APRÈS la validation vocale.
    assert types.index("awaiting_confirmation") < types.index("final")
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "termine"
    assert final["form"]["nom"]["valeur"] == "Martin"

    # Résultat stocké + session marquée terminée + connexion fermée.
    stored = await results.get(session.id)
    assert stored["formulaire"]["nom"]["valeur"] == "Martin"
    assert session.statut is SessionStatus.COMPLETED
    assert conn.closed is True

    # Métriques instrumentées (OBS-10.2).
    snap = metrics.snapshot()
    assert snap["counters"]["sessions_completed"] == 1
    assert snap["counters"]["recaps_started"] == 1
    assert snap["counters"]["user_turns"] >= 2
    assert snap["latencies"]["form_state_latency_ms"]["count"] >= 1


async def test_tour_par_texte_remplit_le_formulaire():
    """Un message de contrôle user_text est traité comme un tour de parole."""
    form = FormDefinition(
        account_id=1, form_id="consult", titre="Consultation",
        fields=[FormField("nom", "Nom", FieldType.STRING, required=True)],
    )
    session = LiveSession(account_id=1, form_id="consult")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    results = InMemorySessionResultStore()

    agent = StubSpeechAgent()  # aucun script : le tour vient du texte client
    agent_session = await agent.open(persona="p", voice="v", language=form_langue())
    conn = FakeConnection(
        [
            Control({"type": "user_text", "text": "le patient s'appelle Martin"}),
            Control({"type": "user_text", "text": "oui c'est bon"}),  # validation vocale
        ]
    )

    uc = RunLiveDialogue(FakeExtractor(), results, sessions)
    await asyncio.wait_for(uc.execute(conn, agent_session, form, session), timeout=5)

    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "termine"
    assert final["form"]["nom"]["valeur"] == "Martin"
    # L'écho du transcript utilisateur a bien été envoyé.
    assert any(m.get("type") == "transcript" and m.get("speaker") == "user" for m in conn.sent_json)


class _NoopExtractor:
    async def update(self, transcript, form, partiel, *, allow_overwrite=False):
        return partiel


class FakeTextAgent:
    """Agent piloté texte (capacité TextDrivenSession) : répond à chaque user_text."""

    def __init__(self) -> None:
        import asyncio as _aio

        from app.application.ports.speech_agent import AgentTurnEnd, Transcript

        self._q: _aio.Queue = _aio.Queue()
        self.user_texts: list[str] = []
        self._q.put_nowait(Transcript("Bonjour, j'écoute.", "agent", True))
        self._q.put_nowait(AgentTurnEnd())

    async def send_audio(self, frame: bytes) -> None:
        pass

    async def end_user_turn(self) -> None:
        pass

    async def send_user_text(self, text: str) -> None:
        from app.application.ports.speech_agent import AgentTurnEnd, Transcript

        self.user_texts.append(text)
        await self._q.put(Transcript("Et ensuite ?", "agent", True))
        await self._q.put(AgentTurnEnd())

    async def events(self):
        while True:
            ev = await self._q.get()
            if ev is None:
                return
            yield ev

    async def close(self) -> None:
        await self._q.put(None)


async def test_user_text_transmis_a_l_agent_conversationnel():
    """Sans complétion, la réplique tapée est transmise à l'agent pour qu'il réponde."""
    form = FormDefinition(
        account_id=1, form_id="consult", titre="Consultation",
        fields=[FormField("nom", "Nom", FieldType.STRING, required=True)],
    )
    session = LiveSession(account_id=1, form_id="consult")
    sessions = InMemorySessionRepo()
    await sessions.add(session)

    agent = FakeTextAgent()
    conn = FakeConnection(
        [Control({"type": "user_text", "text": "bonjour"}), Control({"type": "stop"})]
    )

    uc = RunLiveDialogue(_NoopExtractor(), InMemorySessionResultStore(), sessions)
    await asyncio.wait_for(uc.execute(conn, agent, form, session), timeout=5)

    assert agent.user_texts == ["bonjour"]  # le texte a bien atteint l'agent


async def test_cloture_incomplet_apres_plafond_de_tours():
    form = FormDefinition(
        account_id=1,
        form_id="consult",
        titre="Consultation",
        fields=[FormField("nom", "Nom", FieldType.STRING, required=True)],
    )
    session = LiveSession(account_id=1, form_id="consult")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    results = InMemorySessionResultStore()

    agent = StubSpeechAgent(script=[ScriptedTurn("je ne sais pas", "d'accord")])
    agent_session = await agent.open(persona="p", voice="v", language=form_langue())
    conn = FakeConnection([Control({"type": "end_turn"})])

    uc = RunLiveDialogue(_NoopExtractor(), results, sessions, max_user_turns=1)
    await asyncio.wait_for(uc.execute(conn, agent_session, form, session), timeout=5)

    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "incomplet"
    assert "nom" not in final["form"]  # champ requis non obtenu
    assert session.statut is SessionStatus.CLOSED
    assert (await results.get(session.id))["statut"] == "incomplet"


def form_langue():
    from app.domain.value_objects import Language

    return Language.FR


# --- Phase récapitulatif : corrections, validation, garde-fous -----------------


class OverwritingExtractor:
    """Extracteur qui pose `nom` selon le prénom cité — n'écrase que si autorisé."""

    def __init__(self) -> None:
        self.overwrite_calls: list[bool] = []

    async def update(
        self,
        transcript: str,
        form: FormDefinition,
        partiel: FormState,
        *,
        allow_overwrite: bool = False,
    ) -> FormState:
        self.overwrite_calls.append(allow_overwrite)
        nouveau = None
        if "Martin" in transcript:
            nouveau = "Martin"
        elif "Dupont" in transcript:
            nouveau = "Dupont"
        if nouveau is not None:
            existant = partiel.values.get("nom")
            if existant is None or allow_overwrite:
                partiel = FormState(values=dict(partiel.values))
                partiel.values["nom"] = FieldValue(nouveau, Confidence.CONFIANT)
        return partiel


def _form_nom() -> FormDefinition:
    return FormDefinition(
        account_id=1, form_id="consult", titre="Consultation",
        fields=[FormField("nom", "Nom", FieldType.STRING, required=True)],
    )


async def _run(conn, agent_session, form, session, extractor, **kwargs):
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    results = InMemorySessionResultStore()
    uc = RunLiveDialogue(extractor, results, sessions, **kwargs)
    await asyncio.wait_for(uc.execute(conn, agent_session, form, session), timeout=5)
    return results


async def test_correction_en_recap_ecrase_le_champ_confiant():
    """« non, le nom c'est Dupont » en phase récap corrige la valeur, sans clore."""
    form = _form_nom()
    session = LiveSession(account_id=1, form_id="consult")
    extractor = OverwritingExtractor()
    agent = StubSpeechAgent()
    agent_session = await agent.open(persona="p", voice="v", language=form_langue())
    conn = FakeConnection(
        [
            Control({"type": "user_text", "text": "le patient s'appelle Martin"}),
            Control({"type": "user_text", "text": "non, le nom c'est Dupont"}),  # correction
            Control({"type": "user_text", "text": "oui c'est bon"}),  # validation
        ]
    )
    results = await _run(conn, agent_session, form, session, extractor)

    # L'extraction en phase récap est bien passée en mode écrasement.
    assert True in extractor.overwrite_calls
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "termine"
    assert final["form"]["nom"]["valeur"] == "Dupont"  # la correction a gagné
    # Après la correction, l'agent a relu le champ corrigé (accusé) avant validation.
    transcripts_agent = [
        m["text"] for m in conn.sent_json
        if m.get("type") == "transcript" and m.get("speaker") == "agent"
    ]
    assert any("Dupont" in t for t in transcripts_agent)
    # PROD-23.4 : l'accusé rappelle l'ancienne valeur, sans relire tout le récapitulatif.
    assert any("Dupont au lieu de Martin" in t for t in transcripts_agent)
    assert (await results.get(session.id))["formulaire"]["nom"]["valeur"] == "Dupont"


async def test_validation_qui_repete_la_valeur_n_est_pas_une_correction():
    """« oui c'est bon, c'est bien Martin » valide : la valeur recréée à l'identique ne compte pas."""
    form = _form_nom()
    session = LiveSession(account_id=1, form_id="consult")
    agent_session = await StubSpeechAgent().open(persona="p", voice="v", language=form_langue())
    conn = FakeConnection(
        [
            Control({"type": "user_text", "text": "le patient s'appelle Martin"}),
            Control({"type": "user_text", "text": "oui c'est bon, c'est bien Martin"}),
        ]
    )
    await _run(conn, agent_session, form, session, OverwritingExtractor())
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "termine"
    agent = [m["text"] for m in conn.sent_json if m.get("type") == "transcript" and m.get("speaker") == "agent"]
    assert not any("corrigé" in t for t in agent)


async def test_infirmation_sans_valeur_relance_sans_clore():
    """« non » sans nouvelle valeur → demande de précision, la session reste ouverte."""
    form = _form_nom()
    session = LiveSession(account_id=1, form_id="consult")
    agent = StubSpeechAgent()
    agent_session = await agent.open(persona="p", voice="v", language=form_langue())
    conn = FakeConnection(
        [
            Control({"type": "user_text", "text": "le patient s'appelle Martin"}),
            Control({"type": "user_text", "text": "non"}),
            Control({"type": "user_text", "text": "oui c'est bon"}),
        ]
    )
    await _run(conn, agent_session, form, session, OverwritingExtractor())

    types = [m["type"] for m in conn.sent_json]
    assert types.count("final") == 1
    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "termine"  # clos seulement à la validation explicite


def _agent_dit(conn) -> list[str]:
    return [
        m["text"] for m in conn.sent_json
        if m.get("type") == "transcript" and m.get("speaker") == "agent"
    ]


async def test_plafond_global_ne_coupe_pas_le_recap():
    """Plafond de tours dépassé en phase récap : le médecin peut encore valider."""
    form = _form_nom()
    session = LiveSession(account_id=1, form_id="consult")
    agent_session = await StubSpeechAgent().open(persona="p", voice="v", language=form_langue())
    conn = FakeConnection(
        [
            Control({"type": "user_text", "text": "le patient s'appelle Martin"}),
            Control({"type": "user_text", "text": "euh attends je réfléchis"}),  # tour 2 = plafond
            Control({"type": "user_text", "text": "non, le nom c'est Dupont"}),  # correction
            Control({"type": "user_text", "text": "oui c'est bon"}),  # tour 4 : validation
        ]
    )
    results = await _run(
        conn, agent_session, form, session, OverwritingExtractor(), max_user_turns=2
    )

    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "termine"
    assert final["form"]["nom"]["valeur"] == "Dupont"
    assert (await results.get(session.id))["statut"] == "termine"


async def test_recap_bloque_clot_en_non_valide_en_l_annoncant(caplog):
    """Tours de récap sans correction ni validation : clôture « non_valide » annoncée."""
    form = _form_nom()
    session = LiveSession(account_id=1, form_id="consult")
    agent_session = await StubSpeechAgent().open(persona="p", voice="v", language=form_langue())
    conn = FakeConnection(
        [
            Control({"type": "user_text", "text": "le patient s'appelle Martin"}),
            Control({"type": "user_text", "text": "euh attends"}),
            Control({"type": "user_text", "text": "je réfléchis encore"}),  # 2e tour bloqué
            Control({"type": "user_text", "text": "oui c'est bon"}),  # jamais traité
        ]
    )
    with caplog.at_level("INFO", logger="app.application.live.orchestrator"):
        results = await _run(
            conn, agent_session, form, session, OverwritingExtractor(), max_recap_turns=2
        )

    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "non_valide"
    assert (await results.get(session.id))["statut"] == "non_valide"
    assert session.statut is SessionStatus.UNVALIDATED
    dit = _agent_dit(conn)
    assert "non validé" in dit[-1]  # l'agent annonce la clôture…
    assert not any("Dites oui pour valider" in t for t in dit[-2:])  # …sans relance avant
    assert "clôture automatique" in caplog.text and "non_valide" in caplog.text


async def test_correction_remet_le_compteur_du_recap_a_zero():
    """Une correction est une avancée : elle ne compte pas comme un tour bloqué."""
    form = _form_nom()
    session = LiveSession(account_id=1, form_id="consult")
    agent_session = await StubSpeechAgent().open(persona="p", voice="v", language=form_langue())
    conn = FakeConnection(
        [
            Control({"type": "user_text", "text": "le patient s'appelle Martin"}),
            Control({"type": "user_text", "text": "euh attends"}),  # bloqué : 1
            Control({"type": "user_text", "text": "non, le nom c'est Dupont"}),  # remis à 0
            Control({"type": "user_text", "text": "hmm"}),  # bloqué : 1
            Control({"type": "user_text", "text": "oui c'est bon"}),
        ]
    )
    await _run(conn, agent_session, form, session, OverwritingExtractor(), max_recap_turns=2)

    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "termine"


async def test_plafond_de_collecte_annonce_la_cloture(caplog):
    """Plafond atteint en collecte : « incomplet », annoncé et journalisé."""
    form = _form_nom()
    session = LiveSession(account_id=1, form_id="consult")
    agent_session = await StubSpeechAgent().open(persona="p", voice="v", language=form_langue())
    conn = FakeConnection([Control({"type": "user_text", "text": "bonjour"})])
    with caplog.at_level("INFO", logger="app.application.live.orchestrator"):
        await _run(conn, agent_session, form, session, OverwritingExtractor(), max_user_turns=1)

    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "incomplet"
    assert "limite d'échanges" in _agent_dit(conn)[-1]
    assert "plafond de 1 tours" in caplog.text


async def test_plafond_releve_selon_le_nombre_de_champs():
    """Long formulaire : le plafond suit le nombre de champs (3 champs × 2 = 6 tours)."""
    form = FormDefinition(
        account_id=1, form_id="consult", titre="Consultation",
        fields=[
            FormField("nom", "Nom", FieldType.STRING, required=True),
            FormField("age", "Âge", FieldType.INT, required=True),
            FormField("motif", "Motif", FieldType.TEXT, required=True),
        ],
    )
    session = LiveSession(account_id=1, form_id="consult")
    agent_session = await StubSpeechAgent().open(persona="p", voice="v", language=form_langue())
    tours = [Control({"type": "user_text", "text": f"phrase {i}"}) for i in range(1, 6)]
    conn = FakeConnection([*tours, Control({"type": "stop"})])
    await _run(
        conn, agent_session, form, session, _NoopExtractor(),
        max_user_turns=2, turns_per_field=2,
    )

    # 5 tours < 6 : pas de clôture sur plafond (seul le `stop` final arrête).
    assert not any(m["type"] == "final" for m in conn.sent_json)


async def test_texte_vide_ne_compte_pas_comme_un_tour():
    """Un tour sans texte (barge-in sans transcription) ne consomme pas le plafond."""
    form = _form_nom()
    session = LiveSession(account_id=1, form_id="consult")
    agent_session = await StubSpeechAgent().open(persona="p", voice="v", language=form_langue())
    conn = FakeConnection(
        [
            Control({"type": "user_text", "text": "   "}),
            Control({"type": "user_text", "text": ""}),
            Control({"type": "user_text", "text": "le patient s'appelle Martin"}),
            Control({"type": "user_text", "text": "oui c'est bon"}),
        ]
    )
    await _run(conn, agent_session, form, session, OverwritingExtractor(), max_user_turns=1)

    final = next(m for m in conn.sent_json if m["type"] == "final")
    assert final["statut"] == "termine"


async def test_stop_en_recap_sauvegarde_non_valide():
    """`stop` (ou déconnexion) pendant le récap : le formulaire complet est gardé, sans passer
    pour un dossier validé par le médecin."""
    form = _form_nom()
    session = LiveSession(account_id=1, form_id="consult")
    agent = StubSpeechAgent()
    agent_session = await agent.open(persona="p", voice="v", language=form_langue())
    conn = FakeConnection(
        [
            Control({"type": "user_text", "text": "le patient s'appelle Martin"}),
            Control({"type": "stop"}),
        ]
    )
    results = await _run(conn, agent_session, form, session, OverwritingExtractor())

    stored = await results.get(session.id)
    assert stored is not None and stored["statut"] == "non_valide"
    assert stored["formulaire"]["nom"]["valeur"] == "Martin"
    assert session.statut is SessionStatus.UNVALIDATED


class ContextRecorderAgent(FakeTextAgent):
    """FakeTextAgent + capacités ContextAware/SpeakDirect (enregistre tout)."""

    def __init__(self) -> None:
        super().__init__()
        self.contexts: list[tuple[str, str]] = []  # (phase, contexte)
        self.said: list[str] = []

    async def update_context(self, context: str, *, phase: str) -> None:
        self.contexts.append((phase, context))

    async def say(self, text: str) -> None:
        self.said.append(text)


async def test_contexte_pousse_a_l_agent_et_say_pour_le_recap():
    form = _form_nom()
    session = LiveSession(account_id=1, form_id="consult")
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    agent = ContextRecorderAgent()
    conn = FakeConnection(
        [
            Control({"type": "user_text", "text": "bonjour"}),  # collecte, incomplet
            Control({"type": "user_text", "text": "le patient s'appelle Martin"}),  # complet
            Control({"type": "user_text", "text": "oui c'est bon"}),
        ]
    )
    uc = RunLiveDialogue(FakeExtractor(), InMemorySessionResultStore(), sessions)
    await asyncio.wait_for(uc.execute(conn, agent, form, session), timeout=5)

    # Contexte poussé en collecte (champ manquant) puis en récap (complet).
    phases = [p for p, _ in agent.contexts]
    assert "collecte" in phases and "recap" in phases
    ctx_collecte = next(c for p, c in agent.contexts if p == "collecte")
    assert "manquant" in ctx_collecte
    # Le récapitulatif a été prononcé via say() (capacité SpeakDirectSession).
    assert any("Martin" in t for t in agent.said)
    # En phase récap, le user_text n'est PAS transmis à l'agent conversationnel.
    assert "oui c'est bon" not in agent.user_texts


async def test_recap_sans_say_replie_sur_transcript_json():
    """Agent sans capacité say (stub) : le récap part en transcript JSON simple."""
    form = _form_nom()
    session = LiveSession(account_id=1, form_id="consult")
    agent = StubSpeechAgent()
    agent_session = await agent.open(persona="p", voice="v", language=form_langue())
    conn = FakeConnection(
        [
            Control({"type": "user_text", "text": "le patient s'appelle Martin"}),
            Control({"type": "user_text", "text": "oui c'est bon"}),
        ]
    )
    await _run(conn, agent_session, form, session, OverwritingExtractor())

    recaps = [
        m for m in conn.sent_json
        if m.get("type") == "transcript" and m.get("speaker") == "agent" and "Martin" in m.get("text", "")
    ]
    assert recaps  # le récapitulatif a bien été envoyé au client malgré l'absence de TTS
