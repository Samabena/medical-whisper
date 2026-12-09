"""Contradictions dans le TEXTE LIBRE via le LLM auto-hébergé (INNO-19.3).

Seuls les champs de type texte sont envoyés (avec le contexte structuré utile) ; le modèle
signale des incohérences internes (« pas de fièvre » et « fébrile », côté droit puis gauche…)
sans jamais proposer de valeur. Réponse en JSON strict ; illisible = aucune alerte.
"""

from __future__ import annotations

import json
import logging

from app.application.coherence.rules import CoherenceAlert
from app.domain.entities import FormDefinition, FormState
from app.domain.value_objects import FieldType
from app.infrastructure.extraction.json_parse import parse_json_objet
from app.infrastructure.llm.openai_compat import OpenAICompatClient

logger = logging.getLogger(__name__)

_CONSIGNE = (
    "Tu relis un formulaire médical rempli par dictée. Signale UNIQUEMENT les contradictions "
    "internes présentes dans les champs de texte libre (entre deux phrases, ou entre le texte "
    "libre et une valeur structurée). N'invente rien, ne juge pas la prise en charge, ne propose "
    "aucune valeur. Si tout est cohérent, rends une liste vide. Messages courts, en français."
)

_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["alertes"],
    "properties": {
        "alertes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["champs", "message"],
                "properties": {
                    "champs": {"type": "array", "items": {"type": "string"}},
                    "message": {"type": "string"},
                },
            },
        }
    },
}


class OpenAICompatFreeTextCoherence:
    def __init__(self, client: OpenAICompatClient, model: str | None = None, max_alerts: int = 3) -> None:
        self._client = client
        self._model = model
        self._max = max_alerts

    async def check(self, form: FormDefinition, state: FormState) -> list[CoherenceAlert]:
        textes = {f.name for f in form.fields if f.type is FieldType.TEXT}
        valeurs = {
            f.name: {"label": f.label, "valeur": state.values[f.name].valeur}
            for f in form.fields
            if f.name in state.values and state.values[f.name].valeur not in (None, "")
        }
        if not any(nom in textes for nom in valeurs):
            return []  # pas de texte libre rempli : rien à demander au LLM
        contenu = await self._client.chat(
            [
                {"role": "system", "content": _CONSIGNE},
                {"role": "user", "content": json.dumps(
                    {"texte_libre": sorted(textes), "formulaire": valeurs}, ensure_ascii=False,
                    default=str,
                )},
            ],
            temperature=0.0,
            response_format={"type": "json_schema",
                             "json_schema": {"name": "coherence", "strict": True, "schema": _SCHEMA}},
            model=self._model,
        )
        try:
            brut = parse_json_objet(contenu).get("alertes", [])
        except ValueError:
            logger.warning("Réponse de cohérence illisible.")
            return []
        connus = {f.name for f in form.fields}
        alertes: list[CoherenceAlert] = []
        for a in brut[: self._max]:
            champs = tuple(c for c in a.get("champs", []) if c in connus)
            message = str(a.get("message", "")).strip()
            if champs and message and any(c in textes for c in champs):
                alertes.append(CoherenceAlert("texte_libre", champs, message[:240]))
        return alertes
