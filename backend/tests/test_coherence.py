"""INNO-19.3 — alertes de cohérence (étapes 1 et 2) : annoncées au récap, confirmées ou corrigées."""

from __future__ import annotations

import asyncio
import json
from datetime import date

from app.application.coherence.checker import CoherenceChecker
from app.application.coherence.rules import (
    CONFIRMEE,
    CORRIGEE,
    CoherenceAlert,
    build_alerts_notice,
    check_internal,
    check_reference,
    check_rules,
    reconcile,
)
from app.application.live.connection import Control
from app.application.live.orchestrator import RunLiveDialogue
from app.application.live.recap import build_recap
from app.domain.entities import FieldValue, FormDefinition, FormField, FormState, LiveSession
from app.domain.value_objects import Confidence, FieldType, Language
from app.infrastructure.extraction.openai_coherence import OpenAICompatFreeTextCoherence
from app.infrastructure.results.memory_store import InMemorySessionResultStore
from app.infrastructure.speech.stub_agent import StubSpeechAgent
from tests.fakes import InMemorySessionRepo
from tests.test_orchestrator import FakeConnection

AUJOURD_HUI = date(2026, 12, 9)

TEMP = FormField("temperature", "Température", FieldType.NUMBER, required=True)
TA = FormField("tension", "Tension artérielle", FieldType.STRING)
TAS = FormField("tas", "Tension systolique", FieldType.NUMBER)
TAD = FormField("tad", "Tension diastolique", FieldType.NUMBER)
SPO2 = FormField("spo2", "Saturation", FieldType.NUMBER)
NAISSANCE = FormField("date_naissance", "Date de naissance", FieldType.DATE)
CONSULT = FormField("date_consultation", "Date de consultation", FieldType.DATE)
ALLERGIES = FormField("allergies", "Allergies connues", FieldType.STRING)
TRAITEMENT = FormField("traitement", "Traitement prescrit", FieldType.STRING, required=True)
TRAITEMENT2 = FormField("traitement_associe", "Médicament associé", FieldType.STRING)
OBS = FormField("observation", "Observation clinique", FieldType.TEXT)


def _form(*fields):
    return FormDefinition(account_id=1, form_id="f", titre="Consultation", fields=list(fields))


def _state(**valeurs):
    return FormState(values={k: FieldValue(v, Confidence.CONFIANT) for k, v in valeurs.items()})


# --- Étape 1 : table de référence ------------------------------------------------------
def test_constante_impossible():
    (a,) = check_reference(_form(TEMP), _state(temperature=57), AUJOURD_HUI)
    assert a.code == "constante_impossible" and a.champs == ("temperature",)
    assert a.severite == "critique" and "57" in a.message and a.statut == "a_verifier"
    assert check_reference(_form(TEMP), _state(temperature=38.5), AUJOURD_HUI) == []
    assert check_reference(_form(SPO2), _state(spo2="120 %"), AUJOURD_HUI)[0].code == "constante_impossible"


def test_tension_dictee_en_cmhg_et_incoherente():
    assert check_reference(_form(TA), _state(tension="12/8"), AUJOURD_HUI) == []
    assert check_reference(_form(TA), _state(tension="120/80"), AUJOURD_HUI) == []
    assert check_reference(_form(TA), _state(tension="8/12"), AUJOURD_HUI)[0].code == "tension_incoherente"
    (a,) = check_reference(_form(TAS, TAD), _state(tas=70, tad=90), AUJOURD_HUI)
    assert a.code == "tension_incoherente" and set(a.champs) == {"tas", "tad"}


def test_dates_impossibles():
    form = _form(NAISSANCE, CONSULT)
    assert check_reference(form, _state(date_naissance="2027-03-01"), AUJOURD_HUI)[0].code == "date_impossible"
    assert check_reference(form, _state(date_naissance="1850-01-01"), AUJOURD_HUI)[0].code == "date_impossible"
    assert check_reference(form, _state(date_consultation="2031-01-01"), AUJOURD_HUI)[0].code == "date_impossible"
    assert check_reference(form, _state(date_naissance="1980-05-12"), AUJOURD_HUI) == []


def test_reference_brouillon_tant_que_non_validee_par_un_medecin():
    (a,) = check_reference(_form(TEMP), _state(temperature=57), AUJOURD_HUI)
    assert a.reference == "brouillon" and a.to_dict()["reference"] == "brouillon"


# --- Étape 2 : contradictions internes -----------------------------------------------
def test_allergie_et_classe_therapeutique():
    form = _form(ALLERGIES, TRAITEMENT)
    (a,) = check_internal(form, _state(allergies="allergie à la pénicilline",
                                       traitement="Augmentin 1 g matin et soir"))
    assert a.code == "allergie_classe" and a.champs == ("allergies", "traitement")
    assert "pénicillines" in a.message
    assert check_internal(form, _state(allergies="aucune", traitement="amoxicilline")) == []
    assert check_internal(form, _state(allergies="sulfamides", traitement="paracétamol")) == []


def test_doublon_dci_et_nom_commercial():
    form = _form(TRAITEMENT, TRAITEMENT2)
    (a,) = check_internal(form, _state(traitement="Doliprane 1 g", traitement_associe="paracétamol 500"))
    assert a.code == "doublon" and "Paracétamol" in a.message
    assert check_internal(form, _state(traitement="Coartem", traitement_associe="Doliprane")) == []


def test_reconcile_confirmee_ou_corrigee():
    form = _form(TEMP, ALLERGIES, TRAITEMENT)
    annoncees = check_rules(form, _state(temperature=57, allergies="pénicilline",
                                          traitement="amoxicilline"), AUJOURD_HUI)
    assert {a.code for a in annoncees} == {"constante_impossible", "allergie_classe"}
    # La température est corrigée, l'allergie maintenue par le médecin.
    apres = check_rules(form, _state(temperature=37, allergies="pénicilline",
                                     traitement="amoxicilline"), AUJOURD_HUI)
    statuts = {a.code: a.statut for a in reconcile(annoncees, apres)}
    assert statuts == {"constante_impossible": CORRIGEE, "allergie_classe": CONFIRMEE}


def test_recap_annonce_les_alertes_avant_la_question():
    form = _form(TEMP)
    state = _state(temperature=57)
    notice = build_alerts_notice(check_rules(form, state, AUJOURD_HUI), Language.FR)
    recap = build_recap(form, state, Language.FR, alerts_notice=notice)
    assert recap.index("Point à vérifier") < recap.index("Est-ce que tout est correct")
    assert build_alerts_notice([], Language.FR) == ""


# --- LLM : texte libre seulement -------------------------------------------------------
class ClientLLM:
    def __init__(self, reponse):
        self.reponse, self.appels = reponse, []

    async def chat(self, messages, **kw):
        self.appels.append(messages)
        return self.reponse


async def test_llm_reserve_au_texte_libre():
    rep = json.dumps({"alertes": [
        {"champs": ["observation"], "message": "« Apyrétique » mais fièvre à 39 °C notée."},
        {"champs": ["temperature"], "message": "valeur structurée seule : ignorée"},
        {"champs": ["inconnu"], "message": "champ inventé"},
    ]})
    client = ClientLLM(rep)
    llm = OpenAICompatFreeTextCoherence(client)
    form = _form(TEMP, OBS)
    alertes = await llm.check(form, _state(temperature=39, observation="Patient apyrétique."))
    assert [(a.code, a.champs) for a in alertes] == [("texte_libre", ("observation",))]
    # Sans texte libre rempli, le LLM n'est même pas appelé.
    client.appels.clear()
    assert await llm.check(form, _state(temperature=39)) == []
    assert client.appels == []
    assert await OpenAICompatFreeTextCoherence(ClientLLM("pas du json")).check(
        form, _state(observation="x")) == []


async def test_panne_llm_n_empeche_pas_les_regles():
    class EnPanne:
        async def check(self, form, state):
            raise RuntimeError("LLM indisponible")

    checker = CoherenceChecker(EnPanne(), today=lambda: AUJOURD_HUI)
    (a,) = await checker.check(_form(TEMP), _state(temperature=57))
    assert a.code == "constante_impossible"


# --- Orchestrateur : annonce au récap, alerts[] au résultat -----------------------------
class Extracteur:
    async def update(self, texte, form, etat: FormState, *, allow_overwrite=False):
        for mot in texte.replace(",", " ").split():
            if mot.replace(".", "").isdigit():
                etat.values["temperature"] = FieldValue(float(mot), Confidence.CONFIANT)
        if "amoxicilline" in texte:
            etat.values["traitement"] = FieldValue("amoxicilline", Confidence.CONFIANT)
        if "pénicilline" in texte:
            etat.values["allergies"] = FieldValue("pénicilline", Confidence.CONFIANT)
        return etat


async def _session(messages):
    form = _form(TEMP, ALLERGIES, TRAITEMENT)
    session = LiveSession(account_id=1, form_id="f")
    results = InMemorySessionResultStore()
    agent = await StubSpeechAgent().open(persona="p", voice="v", language=Language.FR)
    conn = FakeConnection(messages)
    uc = RunLiveDialogue(Extracteur(), results, InMemorySessionRepo(),
                         coherence=CoherenceChecker(today=lambda: AUJOURD_HUI))
    await asyncio.wait_for(uc.execute(conn, agent, form, session), timeout=5)
    return conn, await results.get(session.id)


def texte(t):
    return Control({"type": "user_text", "text": t})


async def test_alertes_annoncees_au_recap_puis_marquees_dans_le_resultat():
    conn, resultat = await _session([
        texte("allergie à la pénicilline, température 57, on prescrit amoxicilline"),
        texte("non, la température est de 37"),
        texte("oui c'est correct"),
    ])
    recap = next(m for m in conn.sent_json if m.get("type") == "awaiting_confirmation")
    assert {a["code"] for a in recap["alerts"]} == {"constante_impossible", "allergie_classe"}
    assert "à vérifier" in recap["recap"]
    final = next(m for m in conn.sent_json if m.get("type") == "final")
    statuts = {a["code"]: a["statut"] for a in final["alerts"]}
    assert statuts == {"constante_impossible": "corrigee", "allergie_classe": "confirmee"}
    assert resultat["alerts"] == final["alerts"]
    assert final["form"]["temperature"]["valeur"] == 37  # l'alerte n'a rien modifié elle-même


async def test_sans_alerte_le_resultat_porte_une_liste_vide():
    conn, resultat = await _session([texte("température 38, on prescrit amoxicilline"), texte("oui")])
    recap = next(m for m in conn.sent_json if m.get("type") == "awaiting_confirmation")
    assert recap["alerts"] == [] and "à vérifier" not in recap["recap"]
    assert resultat["alerts"] == []
    assert isinstance(CoherenceAlert("x", ("a",), "m").key, str)
