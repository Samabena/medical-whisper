"""Correcteur final via llama-server (EXTR-15.3) : implémente FormCorrectorPort.

Entrée : la dictée complète de la session (en mémoire, jamais stockée) et l'état courant du
formulaire. Sortie JSON imposée (`response_format`) : `{"corrections": [{champ, ancienne,
nouvelle, type, raison}]}`. Ce ne sont que des PROPOSITIONS : l'application les filtre
(`application/live/correction.py`), la règle « champ confiant non contredit = intouchable »
n'est donc pas confiée au modèle.
"""

from __future__ import annotations

import json
import logging

from app.application.forms.prompt_builder import (
    CORRECTION_TYPES,
    build_correction_prompt,
    build_correction_schema,
)
from app.application.live.completion import form_state_to_dict
from app.domain.entities import FieldCorrection, FormDefinition, FormState
from app.infrastructure.extraction.json_parse import parse_json_objet
from app.infrastructure.llm.openai_compat import OpenAICompatClient

logger = logging.getLogger(__name__)


def build_correction_input(transcript: str, form: FormDefinition, state: FormState) -> str:
    etat = json.dumps(form_state_to_dict(state), ensure_ascii=False)
    return f"Formulaire actuel (JSON) :\n{etat}\n\nDictée complète :\n{transcript}"


def parse_corrections(contenu: str) -> list[FieldCorrection]:
    """Corrections lisibles de la réponse ; les entrées mal formées sont ignorées."""
    data = parse_json_objet(contenu)
    brutes = data.get("corrections") if isinstance(data, dict) else None
    corrections: list[FieldCorrection] = []
    for c in brutes or []:
        if not isinstance(c, dict) or not c.get("champ") or c.get("nouvelle") is None:
            continue
        type_ = c.get("type") if c.get("type") in CORRECTION_TYPES else "contradiction"
        corrections.append(
            FieldCorrection(
                champ=str(c["champ"]),
                ancienne=c.get("ancienne"),
                nouvelle=c["nouvelle"],
                raison=str(c.get("raison") or "")[:200],
                type=type_,
            )
        )
    return corrections


class OpenAICompatCorrector:
    def __init__(self, client: OpenAICompatClient, model: str | None = None) -> None:
        self._client = client
        self._model = model

    async def propose(
        self, transcript: str, form: FormDefinition, state: FormState
    ) -> list[FieldCorrection]:
        if not transcript.strip():
            return []
        contenu = await self._client.chat(
            [
                {"role": "system", "content": build_correction_prompt(form)},
                {"role": "user", "content": build_correction_input(transcript, form, state)},
            ],
            temperature=0.0,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "corrections",
                    "strict": True,
                    "schema": build_correction_schema(form),
                },
            },
            model=self._model,
        )
        try:
            return parse_corrections(contenu)
        except ValueError as exc:
            logger.warning("Réponse de correction illisible : %s", exc)
            return []
