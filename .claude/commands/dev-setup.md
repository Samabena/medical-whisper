Configure l'environnement de développement local pour **voice-to-form** (Djeli).

Référence complète : `DEV_LOCAL.md`. Poste Windows : PowerShell 5.1 (Git Bash est cassé),
fichiers écrits sans BOM.

## Étapes

1. Vérifie Python 3.11+ (`python --version`) et Node 22+ (`node --version`).
2. Backend, dans `backend/` :
   ```
   python -m venv .venv                     # si absent
   .venv\Scripts\python.exe -m pip install -r requirements-lock.txt
   .venv\Scripts\python.exe -m pip install -e . --no-deps
   ```
3. Copie `backend/.env.example` → `backend/.env` si absent, puis renseigne a minima
   `JWT_SECRET` (≥ 32 caractères) et `ADMIN_PASSWORD`. Laisse `SPEECH_AGENT=stub` sauf demande.
4. Crée la base et les données de démo : `.venv\Scripts\python.exe scripts\seed_dev.py`
   (imprime la clé API de test).
5. Frontend, dans `frontend/` : `npm ci`.
6. Démarre le backend :
   ```
   .venv\Scripts\python.exe -m uvicorn app.interface.main:app --ws websockets-sansio --port 8000
   ```
   puis le frontend : `npm run dev` (port 5173).
7. Vérifie `GET http://127.0.0.1:8000/health` → `{"status":"ok"}` et la page `/demo`.
8. Lance les tests : `.venv\Scripts\python.exe -m pytest` (résumé : `--junitxml` puis lire
   les compteurs ; la ligne de résumé est masquée) et `npm run build`.

## Signalement

À la fin, liste les étapes manuelles restantes (secrets manquants, GPU Novita éteint,
tunnel 8080 absent, voix Piper non téléchargée, ports occupés…).
