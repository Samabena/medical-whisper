"""Extracteur plat via une API compatible OpenAI (EXTR-12.4) : implémente FlatExtractorPort.

Cible : `llama-server` (Qwen3-Omni) sur notre GPU. Même schéma plat et même consigne que
l'extracteur Ollama (`prompt_builder`), mais la sortie JSON est **imposée** par
`response_format` (json_schema, converti en grammaire par llama.cpp) à température 0 :
tous les champs sont présents, à `null` s'ils ne sont pas mentionnés.

Extraction « best-effort » : une erreur (réponse illisible, GPU en panne) rend `{}` sans
casser le live. La panne du GPU est gérée côté agent (LIVE-12.5), qui prévient l'utilisateur.
"""

from __future__ import annotations

import logging
from typing import Any

from app.application.forms.prompt_builder import build_extraction_prompt, build_flat_schema
from app.application.ports.llm import LlmError
from app.domain.entities import FormDefinition
from app.infrastructure.extraction.json_parse import parse_json_objet
from app.infrastructure.llm.openai_compat import OpenAICompatClient

logger = logging.getLogger(__name__)


def build_response_format(form: FormDefinition) -> dict[str, Any]:
    """`response_format` OpenAI : schéma plat du formulaire, chaque champ requis (nullable)."""
    schema = build_flat_schema(form)
    schema = {**schema, "required": list(schema["properties"]), "additionalProperties": False}
    return {
        "type": "json_schema",
        "json_schema": {"name": "formulaire", "strict": True, "schema": schema},
    }


class OpenAICompatFlatExtractor:
    def __init__(self, client: OpenAICompatClient, model: str | None = None) -> None:
        self._client = client
        self._model = model

    async def extract(self, transcript: str, form: FormDefinition) -> dict[str, object]:
        if not transcript.strip():
            return {}
        noms = {f.name for f in form.fields}
        try:
            contenu = await self._client.chat(
                [
                    {"role": "system", "content": build_extraction_prompt(form)},
                    {"role": "user", "content": transcript},
                ],
                temperature=0.0,
                response_format=build_response_format(form),
                model=self._model,
            )
            data = parse_json_objet(contenu)
        except (LlmError, ValueError) as exc:
            logger.warning("Extraction openai_compat échouée : %s", exc)
            return {}
        if not isinstance(data, dict):
            return {}
        # Champs inconnus ignorés : le modèle ne peut pas créer de champ hors formulaire.
        return {k: v for k, v in data.items() if v is not None and k in noms}
