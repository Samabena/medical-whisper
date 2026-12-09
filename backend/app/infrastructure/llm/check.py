"""Vérifie le lien backend → llama-server (INF-12.2).

Usage : `python -m app.infrastructure.llm.check` (lit LLM_URL / LLM_API_KEY dans le .env).
Code de sortie 0 si `/models` répond, 1 sinon.
"""

from __future__ import annotations

import asyncio
import sys

from app.application.ports.llm import LlmError
from app.infrastructure.config import get_settings
from app.infrastructure.llm.openai_compat import OpenAICompatClient


async def _main() -> int:
    s = get_settings()
    client = OpenAICompatClient(s.llm_url, api_key=s.llm_api_key or None, timeout_s=10)
    try:
        modeles = await client.list_models()
    except LlmError as exc:
        print(f"ÉCHEC {s.llm_url} : {exc}", file=sys.stderr)
        return 1
    finally:
        await client.aclose()
    print(f"OK {s.llm_url} : {', '.join(modeles) or '(aucun modèle annoncé)'}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
