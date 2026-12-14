"""Suivi de consommation par plateforme (API-24.6) — pas de facturation à ce stade.

Rapport calculé à partir des métadonnées des sessions : nombre de sessions (production et
test), sessions validées, minutes d'audio reçues du médecin, minutes de connexion. Jours
civils UTC, du plus ancien au plus récent, jours sans session inclus (graphes continus).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from app.domain.entities import LiveSession
from app.domain.value_objects import SessionStatus


def _vide(jour: date) -> dict:
    return {
        "jour": jour.isoformat(), "sessions": 0, "sessions_sandbox": 0, "validees": 0,
        "minutes_audio": 0.0, "minutes_connexion": 0.0,
    }


def debut_periode(jours: int, now: datetime | None = None) -> datetime:
    now = now or datetime.now(tz=timezone.utc)
    minuit = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return minuit - timedelta(days=jours - 1)


def usage_report(sessions: list[LiveSession], jours: int, now: datetime | None = None) -> dict:
    debut = debut_periode(jours, now)
    par_jour = {(debut + timedelta(days=i)).date(): _vide((debut + timedelta(days=i)).date())
                for i in range(jours)}
    for s in sessions:
        ligne = par_jour.get(s.cree_a.astimezone(timezone.utc).date())
        if ligne is None:
            continue
        ligne["sessions_sandbox" if s.sandbox else "sessions"] += 1
        if s.statut is SessionStatus.COMPLETED:
            ligne["validees"] += 1
        ligne["minutes_audio"] += (s.audio_secondes or 0.0) / 60
        if s.ouverte_a and s.terminee_a:
            ligne["minutes_connexion"] += max(0.0, (s.terminee_a - s.ouverte_a).total_seconds()) / 60
    lignes = list(par_jour.values())
    for ligne in lignes:
        ligne["minutes_audio"] = round(ligne["minutes_audio"], 2)
        ligne["minutes_connexion"] = round(ligne["minutes_connexion"], 2)
    total = {
        cle: round(sum(ligne[cle] for ligne in lignes), 2) if cle.startswith("minutes") else
        sum(ligne[cle] for ligne in lignes)
        for cle in ("sessions", "sessions_sandbox", "validees", "minutes_audio", "minutes_connexion")
    }
    return {"depuis": debut.date().isoformat(), "jours": lignes, "total": total}
