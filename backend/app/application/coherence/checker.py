"""Vérification de cohérence (INNO-19.3) : règles déterministes + LLM sur le texte libre seulement."""

from __future__ import annotations

import logging
from datetime import date
from typing import Callable

from app.application.coherence.rules import CoherenceAlert, check_rules
from app.application.ports.coherence import FreeTextCoherencePort
from app.domain.entities import FormDefinition, FormState

logger = logging.getLogger(__name__)


class CoherenceChecker:
    def __init__(
        self,
        free_text: FreeTextCoherencePort | None = None,
        today: Callable[[], date] = date.today,
    ) -> None:
        self._free_text = free_text
        self._today = today

    async def check(self, form: FormDefinition, state: FormState) -> list[CoherenceAlert]:
        alertes = check_rules(form, state, self._today())
        if self._free_text is not None:
            try:
                connues = {a.key for a in alertes}
                alertes += [a for a in await self._free_text.check(form, state) if a.key not in connues]
            except Exception as exc:  # noqa: BLE001 — une panne LLM ne bloque pas le récap
                logger.warning("Cohérence du texte libre indisponible : %s", type(exc).__name__)
        return alertes
