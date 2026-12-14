"""SDK serveur Python pour Voice-to-Form Live (INT-5.3).

Usage server-to-server : garde la clé API côté backend. Dépend de `httpx`.
Inclut `verify_signature` pour authentifier les webhooks reçus (EPIC 16).
"""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any, Mapping

import httpx


class VoiceToFormError(RuntimeError):
    def __init__(self, status: int, payload: Any) -> None:
        self.status = status
        self.payload = payload
        super().__init__(f"Voice-to-Form API {status}: {payload}")


class VoiceToFormClient:
    def __init__(self, base_url: str, api_key: str, timeout: float = 10.0) -> None:
        self._base = base_url.rstrip("/")
        self._headers = {"X-API-Key": api_key}
        self._timeout = timeout

    def _request(self, method: str, path: str, **kw) -> dict:
        with httpx.Client(timeout=self._timeout) as client:
            resp = client.request(method, f"{self._base}{path}", headers=self._headers, **kw)
        if resp.status_code >= 300:
            raise VoiceToFormError(resp.status_code, _safe_json(resp))
        return resp.json()

    def create_session(
        self, form_id: str, mode: str = "guide", voice: str | None = None,
        patient_consent: str | None = None, consent_obtained_at: str | None = None,
    ) -> dict:
        """Crée une session live. Renvoie {session_id, mode, voice, ws_url, token, language, form_schema}.

        `mode` : "guide" (conversation), "ambiant" (écoute silencieuse jusqu'au récap) ou
        "dictee" (le médecin dicte, questions ciblées seulement).
        `voice` : identifiant de `list_voices()` ; absent = voix par défaut.
        `patient_consent` : "oral", "ecrit" ou "plateforme" — exigé en mode ambiant (texte à
        présenter : `consent_text()`). `consent_obtained_at` : ISO 8601, défaut maintenant."""
        body: dict = {"form_id": form_id, "mode": mode}
        if voice:
            body["voice"] = voice
        if patient_consent:
            body["patient_consent"] = {"method": patient_consent}
            if consent_obtained_at:
                body["patient_consent"]["obtained_at"] = consent_obtained_at
        return self._request("POST", "/v1/integration/sessions", json=body)

    def consent_text(self) -> dict:
        """Texte d'information du patient (mode ambiant) : {version, langue, texte, methodes}."""
        return self._request("GET", "/v1/consent")

    def list_voices(self) -> dict:
        """Voix proposées : {default, voices: [{id, label, langue, genre, description, statut}]}."""
        return self._request("GET", "/v1/voices")

    def audit_log(self, limit: int = 50, before: int | None = None) -> dict:
        """Journal d'audit de la plateforme : {events: [{id, at, action, acteur, cible, details}],
        next_before}. Passez `next_before` en `before` pour la page suivante."""
        params: dict = {"limit": limit}
        if before is not None:
            params["before"] = before
        return self._request("GET", "/v1/audit", params=params)

    def usage(self, days: int = 30) -> dict:
        """Consommation par jour (UTC) : sessions, dossiers validés, minutes d'audio et de
        connexion ; `total` sur la période. Suivi seulement, aucune facturation."""
        return self._request("GET", "/v1/usage", params={"days": days})

    def list_modes(self) -> dict:
        """Modes de session : {default, modes: [{id, description}]}."""
        return self._request("GET", "/v1/modes")

    def get_result(self, session_id: str, format: str = "json") -> dict:
        """Récupère le formulaire final. 404 tant que la session n'est pas terminée.

        `format="fhir"` : QuestionnaireResponse FHIR R4 au lieu du JSON Djeli."""
        params = {"format": format} if format != "json" else None
        return self._request("GET", f"/v1/integration/sessions/{session_id}/result", params=params)

    def get_questionnaire(self, form_id: str) -> dict:
        """Définition du formulaire en Questionnaire FHIR R4 (référencée par les réponses)."""
        return self._request("GET", f"/v1/integration/forms/{form_id}", params={"format": "fhir"})


def _safe_json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        return resp.text


# --- Webhooks (EPIC 16) ------------------------------------------------------------
WEBHOOK_TOLERANCE_S = 300


class WebhookSignatureError(ValueError):
    """Webhook refusé : signature invalide, en-têtes absents ou message trop ancien."""


def verify_signature(
    secret: str,
    body: bytes,
    timestamp: str,
    signature: str,
    *,
    tolerance_s: int = WEBHOOK_TOLERANCE_S,
    now: float | None = None,
) -> bool:
    """Vérifie un webhook Voice-to-Form.

    - `body` : corps BRUT de la requête (octets reçus, avant tout parsing JSON) ;
    - `timestamp` : en-tête `X-VTF-Timestamp` ; `signature` : en-tête `X-VTF-Signature`.
    Vrai si l'une des signatures `v1=` (deux pendant une rotation de secret) correspond,
    comparée en temps constant, et si le message a moins de `tolerance_s` secondes (rejeu).
    """
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs((now if now is not None else time.time()) - ts) > tolerance_s:
        return False
    message = str(ts).encode("ascii") + b"." + body
    attendue = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    for partie in (signature or "").split(","):
        schema, _, valeur = partie.strip().partition("=")
        if schema == "v1" and hmac.compare_digest(valeur, attendue):
            return True
    return False


def parse_webhook(
    secret: str, body: bytes, headers: Mapping[str, str], *, tolerance_s: int = WEBHOOK_TOLERANCE_S
) -> dict:
    """Vérifie puis décode un webhook ; lève `WebhookSignatureError` s'il est refusé.

    Pensez aussi à ignorer un `event_id` déjà traité (dédoublonnage) et, pour
    `form.updated`, tout `data.seq` inférieur au dernier reçu pour la session.
    """
    import json

    h = {k.lower(): v for k, v in headers.items()}
    if not verify_signature(
        secret, body, h.get("x-vtf-timestamp", ""), h.get("x-vtf-signature", ""),
        tolerance_s=tolerance_s,
    ):
        raise WebhookSignatureError("Signature de webhook invalide ou message trop ancien.")
    return json.loads(body)
