"""Exemple de récepteur de webhooks Voice-to-Form (FastAPI) — SDK-16.6.

    pip install fastapi uvicorn httpx
    VTF_WEBHOOK_SECRET=whsec_... VTF_API_KEY=... uvicorn webhook_receiver:app --port 8001

Règles :
- vérifier la signature sur le corps BRUT (`await request.body()`), jamais sur un JSON re-sérialisé ;
- répondre 2xx vite (< 10 s) et traiter ensuite : sinon Voice-to-Form réessaie ;
- dédoublonner par `event_id` (un réessai peut arriver après un succès non acquitté) ;
- `form.updated` : ignorer un `data.seq` inférieur au dernier reçu pour la session.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from voice_to_form_client import VoiceToFormClient, WebhookSignatureError, parse_webhook  # noqa: E402

SECRET = os.environ["VTF_WEBHOOK_SECRET"]
vtf = VoiceToFormClient(os.environ.get("VTF_BASE_URL", "http://localhost:8000"),
                        os.environ.get("VTF_API_KEY", ""))
app = FastAPI()
_vus: set[str] = set()          # en production : table avec contrainte d'unicité
_dernier_seq: dict[str, int] = {}


def traiter(evt: dict) -> None:
    session_id = evt.get("session_id")
    if evt["type"] == "form.updated":
        seq = evt["data"]["seq"]
        if seq <= _dernier_seq.get(session_id, 0):
            return  # état plus ancien que celui déjà reçu
        _dernier_seq[session_id] = seq
        print("Champs mis à jour :", evt["data"]["champs"])
    elif evt["type"] in ("session.completed", "session.incomplete"):
        # Mode léger : le résultat se lit avec la clé d'API (rétention courte côté Voice-to-Form).
        resultat = evt.get("data") or vtf.get_result(session_id)
        print(evt["type"], session_id, resultat)
    elif evt["type"] == "webhook.test":
        print("Webhook de test reçu :", evt["event_id"])


@app.post("/hooks/voice-to-form")
async def recevoir(request: Request, taches: BackgroundTasks) -> dict:
    corps = await request.body()
    try:
        evt = parse_webhook(SECRET, corps, request.headers)
    except WebhookSignatureError:
        raise HTTPException(status_code=401, detail="signature invalide")
    if evt["event_id"] not in _vus:
        _vus.add(evt["event_id"])
        taches.add_task(traiter, evt)
    return {"ok": True}
