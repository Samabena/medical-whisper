"""LIVE-20.2 — budget de latence d'un tour."""

from app.application.live.turn_timing import TurnTiming


class Horloge:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_budget_complet_par_etape():
    h = Horloge()
    tt = TurnTiming(h)
    tt.endpoint()
    h.t = 0.30
    tt.user_final()
    h.t = 0.55
    tt.agent_text()
    h.t = 0.70
    assert tt.first_audio() == {
        "endpoint_to_transcript_ms": 300,
        "transcript_to_agent_text_ms": 250,
        "agent_text_to_audio_ms": 150,
        "total_ms": 700,
    }


def test_un_seul_budget_par_tour():
    h = Horloge()
    tt = TurnTiming(h)
    tt.endpoint()
    h.t = 0.5
    assert tt.first_audio() is not None
    h.t = 0.6
    assert tt.first_audio() is None  # les chunks suivants du même tour ne comptent pas


def test_sans_endpoint_le_tour_part_du_transcript():
    h = Horloge()
    tt = TurnTiming(h)
    tt.user_final()  # texte tapé : pas de VAD
    h.t = 0.4
    budget = tt.first_audio()
    assert budget["endpoint_to_transcript_ms"] is None
    assert budget["total_ms"] == 400


def test_nouvelle_phrase_avant_la_reponse_repart_de_zero():
    h = Horloge()
    tt = TurnTiming(h)
    tt.endpoint()
    tt.user_final()
    h.t = 2.0
    tt.endpoint()  # le médecin reprend avant que l'agent réponde
    h.t = 2.2
    tt.user_final()
    h.t = 2.5
    assert tt.first_audio()["total_ms"] == 500


def test_son_hors_tour_ignore():
    tt = TurnTiming(Horloge())
    tt.agent_text()  # salutation : aucun tour utilisateur en cours
    assert tt.first_audio() is None
