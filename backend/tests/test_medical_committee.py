"""OPS-25.4 — Comité médical : 3 médecins valident la table des alertes et chaque version du lexique."""

from __future__ import annotations

import asyncio
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.application import committee as comite
from app.application.coherence import reference as ref
from app.application.coherence.rules import CoherenceAlert
from app.application.committee import ALERTES, LEXIQUE, MedicalCommittee
from app.domain.errors import ConflictError, NotFoundError, ValidationError
from app.infrastructure.stt.lexicon import Lexicon, load_lexicon
from app.interface import deps
from app.interface.main import create_app
from tests.fakes import InMemoryCommitteeRepo


@pytest.fixture(autouse=True)
def statuts_propres():
    avant = dict(comite._STATUTS)
    yield
    comite._STATUTS.clear()
    comite._STATUTS.update(avant)


def _comite(lexicon=None) -> MedicalCommittee:
    return MedicalCommittee(InMemoryCommitteeRepo(), lexicon or load_lexicon(), requis=3)


def _trois_medecins(uc):
    return [asyncio.run(uc.ajouter_membre(f"Dr {n}", "médecine générale")) for n in ("Koné", "Yao", "Diallo")]


def test_trois_approbations_valident_la_version_en_service():
    uc = _comite()
    medecins = _trois_medecins(uc)
    version = uc.version(ALERTES)
    for i, m in enumerate(medecins):
        etat = asyncio.run(uc.consigner(ALERTES, version, m.id, True, saisi_par="admin@local"))
        assert etat["approbations"] == i + 1
    assert etat["statut"] == "validee" and comite.statut_en_service(ALERTES) == "validee"
    assert ref.reference_status() == "validee"
    alerte = CoherenceAlert(code="c", champs=["x"], message="m")
    assert alerte.reference == "validee"
    assert comite.statut_en_service(LEXIQUE) == "brouillon"  # chaque référentiel est validé à part


def test_un_refus_bloque_et_doit_etre_motive():
    uc = _comite()
    a, b, c = _trois_medecins(uc)
    v = uc.version(ALERTES)
    with pytest.raises(ValidationError):
        asyncio.run(uc.consigner(ALERTES, v, a.id, False))
    asyncio.run(uc.consigner(ALERTES, v, a.id, False, "SpO2 minimale trop basse"))
    asyncio.run(uc.consigner(ALERTES, v, b.id, True))
    etat = asyncio.run(uc.consigner(ALERTES, v, c.id, True))
    assert etat["statut"] == "refusee"
    # Le médecin change d'avis : son dernier avis fait foi.
    etat = asyncio.run(uc.consigner(ALERTES, v, a.id, True, "Borne corrigée dans la discussion"))
    assert etat["statut"] == "validee" and len(etat["avis"]) == 3


def test_nouvelle_version_du_lexique_a_revalider():
    lex1 = Lexicon(entries=tuple(load_lexicon().entries[:10]))
    uc = _comite(lex1)
    medecins = _trois_medecins(uc)
    v1 = uc.version(LEXIQUE)
    for m in medecins:
        asyncio.run(uc.consigner(LEXIQUE, v1, m.id, True))
    assert comite.statut_en_service(LEXIQUE) == "validee"

    # Un terme ajouté : autre empreinte, la validation précédente ne vaut plus.
    lex2 = Lexicon(entries=tuple(load_lexicon().entries[:11]))
    uc2 = MedicalCommittee(uc._repo, lex2, requis=3)
    assert uc2.version(LEXIQUE) != v1
    assert asyncio.run(uc2.rafraichir())[LEXIQUE] == "brouillon"
    with pytest.raises(ConflictError):  # avis sur une version qui n'est plus en service
        asyncio.run(uc2.consigner(LEXIQUE, v1, medecins[0].id, True))


def test_medecin_desactive_ne_compte_plus():
    uc = _comite()
    a, b, c = _trois_medecins(uc)
    v = uc.version(ALERTES)
    for m in (a, b, c):
        asyncio.run(uc.consigner(ALERTES, v, m.id, True))
    asyncio.run(uc.activer(c.id, False))
    assert comite.statut_en_service(ALERTES) == "en_revue"
    with pytest.raises(NotFoundError):
        asyncio.run(uc.consigner(ALERTES, v, c.id, True))


def test_alertes_non_utilisees_en_donnees_reelles_tant_que_non_validees(monkeypatch):
    class Reglages:
        real_patient_data = True

    monkeypatch.setattr(deps, "get_settings", lambda: Reglages())
    monkeypatch.setattr(deps, "_coherence_checker_construit", lambda: "verificateur")
    assert deps.coherence_checker() is None
    comite._STATUTS[ALERTES] = "validee"
    assert deps.coherence_checker() == "verificateur"


def test_api_admin_du_comite():
    repo = InMemoryCommitteeRepo()
    app = create_app()
    app.dependency_overrides[deps.require_admin] = lambda: "admin@local"
    app.dependency_overrides[deps.medical_committee] = lambda: MedicalCommittee(repo, load_lexicon(), requis=3)
    client = TestClient(app)

    vue = client.get("/admin/api/committee").json()
    assert {r["referentiel"] for r in vue["referentiels"]} == {"alertes", "lexique"}
    assert all(r["statut"] == "brouillon" for r in vue["referentiels"])

    m = client.post("/admin/api/committee/members", json={"nom": "Dr Koné", "specialite": "pédiatrie"}).json()
    detail = client.get("/admin/api/committee/referentiels/alertes").json()
    assert detail["contenu"]["constantes"][0]["code"] == "temperature"
    r = client.post("/admin/api/committee/referentiels/alertes/decisions",
                    json={"version": detail["version"], "member_id": m["id"], "approuve": True})
    assert r.status_code == 200 and r.json()["approbations"] == 1 and r.json()["avis"][0]["saisi_par"] == "admin@local"
    perimee = client.post("/admin/api/committee/referentiels/alertes/decisions",
                          json={"version": "ancienne", "member_id": m["id"], "approuve": True})
    assert perimee.status_code == 409
    assert client.get("/admin/api/committee/referentiels/inconnu").status_code == 404
    lex = client.get("/admin/api/committee/referentiels/lexique").json()
    assert lex["contenu"]["total"] > 100 and "medicaments" in lex["contenu"]["domaines"]

    app.dependency_overrides.pop(deps.require_admin)
    assert client.get("/admin/api/committee").status_code == 401


def test_les_regles_lisent_le_statut_du_comite():
    """Les alertes calculées au récap portent le statut de la version en service."""
    from app.application.coherence.rules import check_rules
    from app.domain.entities import FieldValue, FormDefinition, FormField, FormState
    from app.domain.value_objects import Confidence, FieldType

    form = FormDefinition(account_id=1, form_id="f", titre="t",
                          fields=[FormField("temperature", "Température", FieldType.NUMBER)])
    state = FormState(values={"temperature": FieldValue(55, Confidence.CONFIANT)})
    alertes = check_rules(form, state, date(2026, 12, 14))
    assert alertes and alertes[0].reference == "brouillon"


async def test_depot_sql_du_comite(db_session):
    from app.infrastructure.db.committee_repo import SqlCommitteeRepo

    uc = MedicalCommittee(SqlCommitteeRepo(db_session), load_lexicon(), requis=3)
    medecins = [await uc.ajouter_membre(f"Dr {n}") for n in ("A", "B", "C")]
    v = uc.version(ALERTES)
    for m in medecins:
        etat = await uc.consigner(ALERTES, v, m.id, True, saisi_par="admin@local")
    assert etat["statut"] == "validee"
    assert (await uc.activer(medecins[0].id, False)).actif is False
    assert (await uc.etat_courant(ALERTES))["statut"] == "en_revue"
    assert len(await uc._repo.list_decisions(ALERTES)) == 3
