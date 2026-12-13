"""Outil de rejeu des scénarios live (LIVE-14.7), contre un faux serveur WebSocket.

Le faux serveur joue le rôle du VAD : une phrase = des trames non nulles suivies d'une trame
de silence. À chaque phrase, il renvoie les messages scriptés du scénario.
"""

from __future__ import annotations

import array
import asyncio
import json
import wave
from pathlib import Path

import pytest

from bench.scenarios import (
    Event,
    Journal,
    check,
    flatten_form,
    latencies,
    run_scenario,
)

FIN = object()


def test_budget_de_latence_p50_p95_par_etape():
    """LIVE-20.2 : agrégat p50/p95 des budgets `metrics` publiés par le serveur."""
    from bench.scenarios import latency_budget, percentiles

    assert percentiles([]) == {"p50": None, "p95": None, "n": 0}
    assert percentiles([300, None, 100, 200]) == {"p50": 200, "p95": 300, "n": 3}
    budget = latency_budget([
        {"endpoint_to_transcript_ms": 250, "transcript_to_agent_text_ms": 200,
         "agent_text_to_audio_ms": 100, "total_ms": 550},
        {"endpoint_to_transcript_ms": None, "transcript_to_agent_text_ms": 400,
         "agent_text_to_audio_ms": 120, "total_ms": 520},
    ])
    assert budget["total_ms"] == {"p50": 520, "p95": 550, "n": 2}
    assert budget["endpoint_to_transcript_ms"]["n"] == 1


class FakeServerWs:
    def __init__(self, reponses: dict[int, list], *, server_vad: bool = True) -> None:
        self.reponses = reponses  # n° de phrase → messages (dict JSON ou bytes audio)
        self.sortie: asyncio.Queue = asyncio.Queue()
        self.sortie.put_nowait(json.dumps({"type": "session_config", "server_vad": server_vad}))
        self.en_parole = False
        self.phrases = 0
        self.textes: list[dict] = []
        self.ferme = False

    async def send(self, data) -> None:
        if self.ferme:
            raise ConnectionError("fermé")
        if isinstance(data, str):
            self.textes.append(json.loads(data))
            return
        if any(data):
            self.en_parole = True
        elif self.en_parole:
            self.en_parole = False
            self.phrases += 1
            for m in self.reponses.get(self.phrases, []):
                self.sortie.put_nowait(m if isinstance(m, bytes) else json.dumps(m))

    async def recv(self):
        m = await self.sortie.get()
        if m is FIN:
            raise ConnectionError("fermé")
        return m

    async def close(self) -> None:
        self.ferme = True
        self.sortie.put_nowait(FIN)


def _wav(dossier: Path, nom: str, ms: int = 100) -> None:
    with wave.open(str(dossier / nom), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(array.array("h", [3000] * (16 * ms)).tobytes())


@pytest.fixture
def audio(tmp_path: Path) -> Path:
    for nom in ("a.wav", "b.wav", "oui.wav"):
        _wav(tmp_path, nom)
    return tmp_path


def _run(ws, scenario, audio_dir, **kw):
    return asyncio.run(run_scenario(ws, scenario, audio_dir, realtime=False, **kw))


FORM = {"patient_nom": {"valeur": "Kouassi", "confiance": "confiant"},
        "patient_age": {"valeur": 45, "confiance": "confiant"}}


def test_collecte_recap_validation(audio):
    ws = FakeServerWs({
        1: [{"type": "transcript", "speaker": "user", "text": "Kouassi 45 ans"},
            b"\x01\x00" * 100, {"type": "transcript", "speaker": "agent", "text": "Motif ?"},
            {"type": "form_state", "state": FORM}],
        2: [{"type": "awaiting_confirmation", "recap": "Kouassi, 45 ans"}, b"\x01\x00" * 100],
        3: [{"type": "final", "statut": "termine", "form": FORM}],
    })
    scenario = {
        "id": "collecte",
        "steps": [
            {"say": "a.wav"}, {"wait": "agent_quiet", "quiet_ms": 50, "timeout": 2},
            {"say": "b.wav"}, {"wait": "awaiting_confirmation", "timeout": 2},
            {"say": "oui.wav"},
        ],
        "expect": {"statut": "termine", "champs": {"patient_nom": "Kouassi", "patient_age": 45},
                   "present": ["awaiting_confirmation"], "absent": ["error"]},
    }
    res = _run(ws, scenario, audio)
    assert res.ok, res.failures
    assert res.server_vad is True and res.statut == "termine"
    assert res.user_transcripts == ["Kouassi 45 ans"] and res.agent_transcripts == ["Motif ?"]
    assert len(res.latencies_ms) == 2  # phrases 1 et 2 suivies d'un son de l'agent
    assert ws.textes == [{"type": "stop"}]  # jamais de end_turn : c'est le serveur qui découpe


def test_serveur_sans_vad_serveur_signale():
    ws = FakeServerWs({}, server_vad=False)
    res = _run(ws, {"id": "x", "steps": [{"pause_ms": 10}]}, Path("."))
    assert not res.ok
    assert "server_vad" in res.failures[0]


def test_barge_in_parle_quand_l_agent_parle(audio):
    ws = FakeServerWs({
        1: [b"\x01\x00" * 100],
        2: [{"type": "interrupted"}],
    })
    scenario = {"id": "barge", "steps": [{"say": "a.wav"}, {"barge_in": "b.wav", "after_ms": 10, "timeout": 2},
                                          {"pause_ms": 50}],
                "expect": {"present": ["interrupted"]}}
    res = _run(ws, scenario, audio)
    assert res.ok, res.failures
    assert ws.phrases == 2


def test_attente_sans_reponse_echoue_proprement(audio):
    ws = FakeServerWs({})
    res = _run(ws, {"id": "t", "steps": [{"say": "a.wav"}, {"wait": "awaiting_confirmation", "timeout": 0.2}]},
               audio)
    assert not res.ok
    assert "rien après" in res.failures[0]


def test_deconnexion_puis_resultat_absent(audio):
    ws = FakeServerWs({1: [{"type": "form_state", "state": FORM}]})
    appels = []

    async def resultat():
        appels.append(1)
        return None  # 404 : rien d'enregistré pendant la collecte

    scenario = {"id": "deco", "steps": [{"say": "a.wav"}, {"wait": "form_state", "timeout": 2}, {"close": True}],
                "expect": {"statut": None}}
    res = _run(ws, scenario, audio, fetch_result=resultat)
    assert res.ok, res.failures
    assert ws.ferme and appels == [1]
    assert ws.textes == []  # coupure brutale : pas de « stop »


def test_etape_operateur_attend_l_action_manuelle():
    ws = FakeServerWs({})
    vus = []
    res = _run(ws, {"id": "op", "steps": [{"operator": "Coupez le GPU"}]}, Path("."), operator=vus.append)
    assert res.ok and "Coupez le GPU" in vus[0]


def test_check_absent_et_transcripts_max():
    j = Journal(lambda: 0.0)
    j.events = [Event(0, "transcript_user"), Event(0, "transcript_user"), Event(0, "interrupted")]
    f = check({"absent": ["interrupted"], "max_user_transcripts": 0, "present": ["final"]}, j, None, None)
    assert len(f) == 3


def test_check_champs_depuis_le_resultat_api():
    j = Journal(lambda: 0.0)
    result = {"statut": "termine", "formulaire": FORM}
    assert check({"statut": "termine", "champs": {"patient_age": 45}}, j, None, result) == []
    f = check({"champs": {"patient_age": 52}}, j, None, result)
    assert "1" not in f[0].split("/")[0] and "patient_age" in f[0]


def test_latences_premier_son_apres_chaque_phrase():
    events = [Event(1.2, "agent_audio"), Event(1.3, "agent_audio"), Event(5.5, "agent_audio")]
    # phrase 1 finie à 1,0 → son à 1,2 ; phrase 2 (3,0→4,0) → son à 5,5 ; phrase 3 sans réponse
    assert latencies(events, [(0.0, 1.0), (3.0, 4.0), (6.0, 7.0)]) == [200, 1500]


def test_flatten_form():
    assert flatten_form(FORM) == {"patient_nom": "Kouassi", "patient_age": 45}
    assert flatten_form(None) == {}
