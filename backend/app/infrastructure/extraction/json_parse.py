"""Parsing tolérant des sorties JSON d'un LLM (commun aux extracteurs Ollama et OpenAI)."""

from __future__ import annotations

import json
import re

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def parse_json_objet(contenu: str) -> dict[str, object]:
    """Parse le JSON renvoyé par le LLM, tolérant aux blocs ```json``` et au texte autour.

    Certains modèles (gpt-oss) n'appliquent pas strictement `format=schema` et enrobent
    le JSON dans un bloc Markdown ou ajoutent du texte. On récupère le premier objet JSON.
    """
    contenu = contenu.strip()
    fence = _FENCE.search(contenu)
    if fence:
        contenu = fence.group(1).strip()
    try:
        return json.loads(contenu)
    except (ValueError, TypeError):
        pass
    debut, fin = contenu.find("{"), contenu.rfind("}")
    if 0 <= debut < fin:
        return json.loads(contenu[debut : fin + 1])
    raise ValueError("aucun objet JSON exploitable")
