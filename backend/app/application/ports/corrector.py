"""Port de correction finale (LIVE-15.2).

Avant le récapitulatif, un correcteur relit TOUTE la dictée et l'état du formulaire, et
PROPOSE des corrections (cohérence, formats, lexique). Il ne décide pas : les règles
d'acceptation sont appliquées par l'application (`application/live/correction.py`).
"""

from __future__ import annotations

from typing import Protocol

from app.domain.entities import FieldCorrection, FormDefinition, FormState


class FormCorrectorPort(Protocol):
    async def propose(
        self, transcript: str, form: FormDefinition, state: FormState
    ) -> list[FieldCorrection]:
        """Corrections proposées (liste vide si rien à corriger)."""
        ...
