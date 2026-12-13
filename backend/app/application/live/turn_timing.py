"""LIVE-20.2 — Budget de latence d'un tour, étape par étape.

Un tour commence à la fin de parole de l'utilisateur (endpoint VAD) ou, sans VAD (texte tapé),
à son transcript final. Il se termine au premier son de l'agent. Entre les deux :

    fin de parole → transcript final → 1er texte de l'agent → 1er son

Chaque étape absente (pas d'endpoint, réponse sans texte) vaut `None`. Rien de clinique n'est
conservé : seulement des durées.
"""

from __future__ import annotations

import time
from typing import Callable


class TurnTiming:
    def __init__(self, clock: Callable[[], float] = time.perf_counter) -> None:
        self._clock = clock
        self._reset()

    def _reset(self) -> None:
        self._endpoint: float | None = None
        self._user_final: float | None = None
        self._agent_text: float | None = None

    def endpoint(self) -> None:
        """Fin de parole : ouvre un tour. Une nouvelle phrase avant la réponse repart de zéro,
        c'est la dernière phrase avant la réponse qui compte."""
        self._reset()
        self._endpoint = self._clock()

    def user_final(self) -> None:
        self._user_final = self._clock()

    def agent_text(self) -> None:
        if self._agent_text is None and (self._endpoint is not None or self._user_final is not None):
            self._agent_text = self._clock()

    def first_audio(self) -> dict[str, int | None] | None:
        """Premier son de l'agent : renvoie le budget du tour et le clôt (None hors tour)."""
        debut = self._endpoint if self._endpoint is not None else self._user_final
        if debut is None:
            return None
        now = self._clock()

        def ms(a: float | None, b: float | None) -> int | None:
            return None if a is None or b is None else round((b - a) * 1000)

        budget = {
            "endpoint_to_transcript_ms": ms(self._endpoint, self._user_final),
            "transcript_to_agent_text_ms": ms(self._user_final, self._agent_text),
            "agent_text_to_audio_ms": ms(self._agent_text, now),
            "total_ms": ms(debut, now),
        }
        self._reset()
        return budget
