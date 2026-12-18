# Lancer Djeli sur un poste de développement

Trois façons de faire tourner la plateforme en local, de la plus simple à la plus réaliste :

| Mode | `SPEECH_AGENT` | Ce qu'il faut | Pour tester |
|------|----------------|---------------|-------------|
| Stub | `stub` | rien | interface, API, webhooks, statuts (dialogue scripté) |
| Omni | `omni` | GPU Novita (llama-server Qwen3-Omni) + Piper local | le vrai dialogue vocal |
| Sandwich | `sandwich` | serveur STT + Ollama Cloud + Piper | la variante sans GPU |

Données fictives uniquement : le GPU de test (Novita) est en Californie.

## Installer (une fois)

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.venv\Scripts\python.exe -m pip install -e . --no-deps
.venv\Scripts\python.exe scripts\seed_dev.py      # base SQLite + compte + formulaires + CLÉ API

cd ..\frontend
npm ci
```

Toujours lancer pytest et uvicorn avec `.venv\Scripts\python.exe`, jamais le `python` global.
Après une mise à jour de dépendances : `.venv\Scripts\python.exe scripts\lock_deps.py`.

## Lancer

```powershell
# Backend (API + WebSocket live). --ws websockets-sansio : sans lui, la session est coupée (1011)
# quand un pong et de l'audio partent en même temps vers un client lent.
cd backend
.venv\Scripts\python.exe -m uvicorn app.interface.main:app --ws websockets-sansio --port 8000

# Frontend
cd frontend
npm run dev        # http://localhost:5173
```

Pages : `/demo` (démo publique, clé API du seed), `/dev` (portail développeurs), `/docs`
(guide d'intégration), `/m` (mobile), `/` (Admin : `admin@local` et le mot de passe de
`backend/.env`).

## Mode Omni (vrai dialogue vocal)

1. **GPU** : l'instance Novita doit être allumée et llama-server lancé (`infra/gpu/README.md`).
2. **Tunnel** vers llama-server : `127.0.0.1:8080` → port 8080 de l'instance.
3. **Piper** en local :
   ```powershell
   $env:PIPER_VOICE="C:\…\voice-to-form\backend\voices\fr_FR-siwis-medium.onnx"
   backend\.venv\Scripts\python.exe piper-server\server.py --host 127.0.0.1 --port 5000
   ```
4. **`backend/.env`** :
   ```
   SPEECH_AGENT=omni
   AGENT_BACKEND=openai_compat
   EXTRACTOR_BACKEND=openai_compat
   LLM_URL=http://127.0.0.1:8080/v1
   LLM_API_KEY=<clé de llama-server>
   TTS_BACKEND=piper_http
   PIPER_URL=http://127.0.0.1:5000
   CORS_ORIGINS=["http://localhost:5173"]
   ```
5. Vérifier : `curl http://127.0.0.1:8080/health` puis `/demo` → **Démarrer avec le micro**.

**Utilisez un casque.** Avec des haut-parleurs, le micro reprend la voix de l'agent : le
filtre anti-écho en écarte l'essentiel, mais Omni peut encore « entendre » des phrases que
personne n'a dites.

Pour comprendre ce qu'Omni a entendu : `LOG_TRANSCRIPTS=true` écrit chaque réplique dans le
journal du backend (`[dev] tour N user : …`). Refusé avec `REAL_PATIENT_DATA=true`.

Voix clonée (optionnelle) : serveur `chatterbox-server/` sur le GPU, tunnel sur le port 5100,
puis `TTS_ENGINES={"chatterbox": "http://127.0.0.1:5100"}` et une voix `"tts":
"chatterbox:femme40"` dans `VOICES`.

## Mode sandwich (sans GPU)

```
SPEECH_AGENT=sandwich
STT_BACKEND=whisperlive
WHISPERLIVE_URL=ws://127.0.0.1:9300      # docker compose --profile stt up
AGENT_BACKEND=ollama
EXTRACTOR_BACKEND=ollama
OLLAMA_HOST=https://ollama.com
OLLAMA_API_KEY=<clé Ollama Cloud>
TTS_BACKEND=piper_http
PIPER_URL=http://127.0.0.1:5000
```

## Tests

```powershell
cd backend
.venv\Scripts\python.exe -m pytest          # 699 tests au 2026-12-18
.venv\Scripts\python.exe -m ruff check .
cd ..\frontend
npm run build                               # tsc + vite (application et widget)
```
