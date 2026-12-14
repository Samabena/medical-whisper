"""INNO-19.2 — lexique propre à chaque médecin. Test clé : un nom de patient est refusé à l'entrée."""

from __future__ import annotations

from tests.fakes import InMemoryAuditRepo  # API-24.6 : trace de fin de session

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.application.lexicon.practitioner import (
    IdentityTermRefused,
    PractitionerLexicon,
    identity_values,
    is_identity_field,
)
from app.application.live.connection import Control
from app.application.live.orchestrator import RunLiveDialogue
from app.domain.entities import (
    Account,
    FieldValue,
    FormDefinition,
    FormField,
    FormState,
    LiveSession,
    PractitionerTerm,
)
from app.domain.errors import ValidationError
from app.domain.value_objects import Confidence, FieldType, Language, TermSource, TermStatus
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.stub_agent import StubSpeechAgent
from app.interface import deps
from app.interface.main import create_app
from tests.fakes import InMemoryAccountRepo, InMemoryPractitionerTermRepo, InMemorySessionRepo
from tests.test_orchestrator import FakeConnection

NOM = FormField("nom_patient", "Nom du patient", FieldType.STRING, required=True)
NAISSANCE = FormField("date_naissance", "Date de naissance", FieldType.DATE)
TEL = FormField("telephone", "Téléphone", FieldType.STRING)
MEDOC = FormField("medicament", "Médicament prescrit", FieldType.STRING, required=True)
DIAG = FormField("diagnostic", "Diagnostic", FieldType.STRING)


# --- Filtre d'identité -------------------------------------------------------------
def test_champs_d_identite_detectes():
    assert all(is_identity_field(f) for f in (NOM, NAISSANCE, TEL,
               FormField("prenom", "Prénom", FieldType.STRING),
               FormField("adresse", "Quartier de résidence", FieldType.STRING)))
    assert not is_identity_field(MEDOC) and not is_identity_field(DIAG)


async def test_un_nom_de_patient_est_refuse_a_l_entree_dans_le_lexique():
    repo = InMemoryPractitionerTermRepo()
    lex = PractitionerLexicon(repo)
    # 1) depuis un champ d'identité (épellation du nom du patient)
    with pytest.raises(IdentityTermRefused):
        await lex.propose(1, "dr-42", "Kouassi", source=TermSource.EPELLATION, field=NOM)
    # 2) depuis un autre champ, mais égal au nom du patient de la session en cours
    with pytest.raises(IdentityTermRefused):
        await lex.propose(1, "dr-42", "kouassi", source=TermSource.CORRECTION, field=DIAG,
                          forbidden_values=["Kouassi"])
    # 3) saisi par l'admin dans le domaine « noms »
    with pytest.raises(ValidationError):
        await lex.propose(1, "dr-42", "Kouassi", source=TermSource.ADMIN, domain="noms")
    assert await repo.list(1) == []


def test_pseudonyme_obligatoire():
    with pytest.raises(ValidationError):
        LiveSession(account_id=1, form_id="f", practitioner_id="Dr Jean Dupont")
    with pytest.raises(ValidationError):
        PractitionerTerm(1, "jean.dupont@clinique.ci", "amoxicilline", "medicaments", TermSource.ADMIN)


def test_valeurs_d_identite_de_la_session():
    form = FormDefinition(account_id=1, form_id="f", titre="F", fields=[NOM, MEDOC])
    valeurs = {"nom_patient": FieldValue("Kouassi", Confidence.CONFIANT),
               "medicament": FieldValue("amoxicilline", Confidence.CONFIANT)}
    assert identity_values(form, valeurs) == ["Kouassi"]


async def test_propose_puis_validation_obligatoire_et_recomptage():
    repo = InMemoryPractitionerTermRepo()
    lex = PractitionerLexicon(repo)
    t = await lex.propose(1, "dr-42", "Amoxyl", source=TermSource.EPELLATION, field=MEDOC)
    assert t.statut is TermStatus.PROPOSE and t.domain == "medicaments"
    assert await lex.validated_entries(1, "dr-42") == []  # pas utilisé avant validation
    again = await lex.propose(1, "dr-42", "amoxyl", source=TermSource.CORRECTION, field=MEDOC)
    assert again.id == t.id and again.occurrences == 2
    await lex.set_status(1, t.id, TermStatus.VALIDE)
    (e,) = await lex.validated_entries(1, "dr-42")
    assert (e.term, e.domain, e.type) == ("Amoxyl", "medicaments", "praticien")
    assert await lex.validated_entries(1, "dr-autre") == []  # propre à chaque médecin
    assert await lex.propose(1, None, "x", source=TermSource.ADMIN, domain="actes") is None


# --- Orchestrateur ----------------------------------------------------------------
class Extracteur:
    async def update(self, texte, form, etat: FormState, *, allow_overwrite=False):
        if "Kwasi" in texte:
            etat.values["nom_patient"] = FieldValue("Kwasi", Confidence.INCERTAIN)
        if "zorglub" in texte:
            etat.values["medicament"] = FieldValue("zorglub", Confidence.INCERTAIN)
        return etat


async def _session(messages, repo, practitioner_id="dr-42"):
    form = FormDefinition(account_id=1, form_id="f", titre="F", fields=[NOM, MEDOC])
    session = LiveSession(account_id=1, form_id="f", practitioner_id=practitioner_id)
    sessions = InMemorySessionRepo()
    await sessions.add(session)
    agent = await StubSpeechAgent().open(persona="p", voice="v", language=Language.FR)
    uc = RunLiveDialogue(Extracteur(), InMemorySessionResultStore(), sessions,
                         max_questions=4, max_spellings=2,
                         practitioner_lexicon=PractitionerLexicon(repo))
    await asyncio.wait_for(uc.execute(FakeConnection(messages), agent, form, session), timeout=5)
    return session


def texte(t):
    return Control({"type": "user_text", "text": t})


async def test_epellations_proposees_au_lexique_sauf_le_nom_du_patient():
    repo = InMemoryPractitionerTermRepo()
    session = await _session([
        texte("Le patient s'appelle Kwasi, il prend du zorglub"),
        texte("K, O, U, A, deux S, I"), texte("oui"),      # nom du patient épelé
        texte("A, M, O, X, Y, L"), texte("oui"),           # médicament épelé
        Control({"type": "stop"}),
    ], repo)
    termes = await repo.list(1)
    assert [(t.term, t.source, t.statut) for t in termes] == [
        ("amoxyl", TermSource.EPELLATION, TermStatus.PROPOSE)
    ]
    assert not any("ouassi" in t.term.lower() for t in termes)
    assert session.nb_epellations == 2


async def test_sans_pseudonyme_rien_n_est_appris():
    repo = InMemoryPractitionerTermRepo()
    await _session([
        texte("il prend du zorglub"), texte("A, M, O, X, Y, L"), texte("oui"),
        Control({"type": "stop"}),
    ], repo, practitioner_id=None)
    assert await repo.list(1) == []


# --- API admin -------------------------------------------------------------------------
def _client():
    repo, sessions = InMemoryPractitionerTermRepo(), InMemorySessionRepo()
    app = create_app()
    app.dependency_overrides[deps.require_admin] = lambda: "admin@local"
    app.dependency_overrides[deps.practitioner_lexicon] = lambda: PractitionerLexicon(repo)
    app.dependency_overrides[deps.session_repo] = lambda: sessions
    app.dependency_overrides[deps.audit_repo] = lambda: InMemoryAuditRepo()
    return TestClient(app), repo, sessions


def test_api_admin_ajout_validation_rejet_et_refus_des_noms():
    client, repo, _ = _client()
    base = "/admin/api/accounts/1/practitioner-terms"
    r = client.post(base, json={"practitioner_id": "dr-42", "term": "HTA maligne", "domain": "cim10"})
    assert r.status_code == 201 and r.json()["statut"] == "valide"  # saisi par l'admin = validé
    nom = client.post(base, json={"practitioner_id": "dr-42", "term": "Kouassi", "domain": "noms"})
    assert nom.status_code == 422
    t = asyncio.run(PractitionerLexicon(repo).propose(
        1, "dr-42", "Amoxyl", source=TermSource.EPELLATION, field=MEDOC))
    en_attente = client.get(base, params={"statut": "propose"}).json()
    assert [x["term"] for x in en_attente] == ["Amoxyl"]
    assert client.post(f"{base}/{t.id}/validate").json()["statut"] == "valide"
    assert client.post(f"{base}/{t.id}/reject").json()["statut"] == "rejete"
    assert client.post(f"{base}/999/validate").status_code == 404
    assert client.get("/admin/api/practitioner-domains").json()[0] == "medicaments"


def test_api_statistiques_par_medecin():
    client, _, sessions = _client()
    for pid, ep, co in (("dr-1", 2, 1), ("dr-1", 1, 0), ("dr-2", 0, 3)):
        asyncio.run(sessions.add(LiveSession(account_id=1, form_id="f", practitioner_id=pid,
                                             nb_epellations=ep, nb_corrections=co)))
    asyncio.run(sessions.add(LiveSession(account_id=1, form_id="f")))  # sans médecin : ignorée
    assert client.get("/admin/api/accounts/1/practitioners/stats").json() == [
        {"practitioner_id": "dr-1", "sessions": 2, "epellations": 3, "corrections": 1},
        {"practitioner_id": "dr-2", "sessions": 1, "epellations": 0, "corrections": 3},
    ]


# --- Dépôt SQL ----------------------------------------------------------------------
async def test_depot_sql_et_statistiques(db_session):
    from app.infrastructure.db.repositories import (
        SqlAccountRepo,
        SqlPractitionerTermRepo,
        SqlSessionRepo,
    )

    compte = await SqlAccountRepo(db_session).add(Account(nom="C", email_contact="c@ex.com"))
    lex = PractitionerLexicon(SqlPractitionerTermRepo(db_session))
    t = await lex.propose(compte.id, "dr-42", "Coartem", source=TermSource.EPELLATION, field=MEDOC)
    await lex.propose(compte.id, "dr-42", "coartem", source=TermSource.CORRECTION, field=MEDOC)
    (lu,) = await lex.list(compte.id, "dr-42")
    assert lu.id == t.id and lu.occurrences == 2 and lu.statut is TermStatus.PROPOSE
    await lex.set_status(compte.id, t.id, TermStatus.VALIDE)
    assert [e.term for e in await lex.validated_entries(compte.id, "dr-42")] == ["Coartem"]

    repo = SqlSessionRepo(db_session)
    s = await repo.add(LiveSession(account_id=compte.id, form_id="f", practitioner_id="dr-42"))
    s.nb_epellations, s.nb_corrections = 2, 1
    await repo.update(s)
    assert (await repo.get(s.id)).practitioner_id == "dr-42"
    assert await repo.practitioner_stats(compte.id) == [
        {"practitioner_id": "dr-42", "sessions": 1, "epellations": 2, "corrections": 1}
    ]
