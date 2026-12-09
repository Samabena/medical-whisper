"""Port : contradictions dans les champs de TEXTE LIBRE (INNO-19.3).

Les champs structurés sont vérifiés par des règles déterministes ; le LLM n'est sollicité que
pour le texte libre (observation, motif…), où une règle ne peut pas lire le sens.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from app.domain.entities import FormDefinition, FormState

if TYPE_CHECKING:
    from app.application.coherence.rules import CoherenceAlert


class FreeTextCoherencePort(Protocol):
    async def check(self, form: FormDefinition, state: FormState) -> list["CoherenceAlert"]:
        """Alertes « texte_libre » (jamais de correction) ; liste vide si rien à signaler."""
        ...
