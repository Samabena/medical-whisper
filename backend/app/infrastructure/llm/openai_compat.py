"""Client HTTP minimal pour une API compatible OpenAI (INF-12.2).

Cible : `llama-server` (llama.cpp CUDA) avec Qwen3-Omni sur le GPU Novita, atteint par un
tunnel SSH ou WireGuard. Partagé par l'agent (`OpenAICompatStreamingReply`) et l'extracteur
(`OpenAICompatFlatExtractor`) : une seule pile de connexions vers le GPU.

Erreurs :
- `LlmUnavailableError` : délai dépassé, connexion impossible, 5xx, 401/403 (clé refusée) ;
- `LlmError` : autre refus (400 contexte trop long…) ou réponse illisible.
"""

from __future__ import annotations

import json
import logging
from contextlib import aclosing
from typing import Any, AsyncIterator, Callable

import httpx

from app.application.ports.llm import LlmError, LlmUnavailableError
from app.infrastructure.llm.warm_transport import WarmTransport

logger = logging.getLogger(__name__)

Message = dict[str, Any]



class OpenAICompatClient:
    """Appels `/chat/completions` (flux SSE ou réponse unique) et `/models`."""

    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | None = None,
        model: str = "qwen3-omni",
        timeout_s: float = 30.0,
        connect_timeout_s: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        # Durée de vie des connexions et entretien pendant les sessions : `warm_transport.py`.
        self._warm = None if transport is not None else WarmTransport()
        self._http = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            timeout=httpx.Timeout(timeout_s, connect=connect_timeout_s),
            transport=transport or self._warm,
        )

    def keep_warm(self) -> Callable[[], None]:
        """Garde les connexions ouvertes (une session commence) ; rend de quoi arrêter."""
        if self._warm is None:
            return lambda: None
        return self._warm.hold(lambda: self._http.build_request("GET", "/models"))

    async def _post(self, payload: dict[str, Any], *, stream: bool = False) -> httpx.Response:
        """POST `/chat/completions`, retenté UNE fois si le serveur ferme sans répondre.

        Aucun octet de réponse n'est arrivé : rejouer la requête ne répète rien à l'utilisateur.
        Un délai dépassé ou une connexion refusée n'est pas retenté (vraie panne)."""

        def requete() -> httpx.Request:
            return self._http.build_request("POST", "/chat/completions", json=payload)

        try:
            return await self._http.send(requete(), stream=stream)
        except httpx.RemoteProtocolError as exc:
            logger.info("Connexion LLM fermée sans réponse, nouvelle tentative : %r", exc)
            return await self._http.send(requete(), stream=stream)

    @staticmethod
    def _check_status(resp: httpx.Response, body: bytes | None = None) -> None:
        if resp.status_code < 400:
            return
        detail = (body if body is not None else resp.content)[:300].decode("utf-8", "replace")
        msg = f"LLM HTTP {resp.status_code} : {detail}"
        if resp.status_code >= 500 or resp.status_code in (401, 403):
            raise LlmUnavailableError(msg)
        raise LlmError(msg)

    async def stream_chat(
        self,
        messages: list[Message],
        *,
        max_tokens: int = 1024,
        temperature: float = 0.6,
        model: str | None = None,
    ) -> AsyncIterator[str]:
        """Génère les morceaux de texte de la réponse au fil du flux SSE.

        Fermer le générateur (`aclose`, ex. sur barge-in) ferme la requête HTTP : la
        génération côté serveur s'arrête quand la connexion tombe.
        """
        payload = {
            "model": model or self.model,
            "messages": messages,
            "stream": True,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        try:
            async with aclosing(await self._post(payload, stream=True)) as resp:
                if resp.status_code >= 400:
                    self._check_status(resp, await resp.aread())
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    try:
                        chunk = json.loads(data)
                    except ValueError:
                        # Pas le contenu : la réponse du LLM peut citer le patient.
                        logger.debug("Ligne SSE illisible ignorée (%d caractères)", len(data))
                        continue
                    for choice in chunk.get("choices") or []:
                        bout = (choice.get("delta") or {}).get("content")
                        if bout:
                            yield bout
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise LlmUnavailableError(f"LLM injoignable : {exc!r}") from exc

    async def chat(
        self,
        messages: list[Message],
        *,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> str:
        """Réponse complète (non streamée) : le texte du premier choix."""
        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if response_format is not None:
            payload["response_format"] = response_format
        try:
            resp = await self._post(payload)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise LlmUnavailableError(f"LLM injoignable : {exc!r}") from exc
        self._check_status(resp)
        try:
            return resp.json()["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LlmError(f"Réponse LLM illisible : {resp.text[:200]!r}") from exc

    async def list_models(self) -> list[str]:
        """Identifiants servis par `/models` (vérification du lien, INF-12.2)."""
        try:
            resp = await self._http.get("/models")
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise LlmUnavailableError(f"LLM injoignable : {exc!r}") from exc
        self._check_status(resp)
        return [m.get("id", "") for m in resp.json().get("data", [])]

    async def aclose(self) -> None:
        await self._http.aclose()
