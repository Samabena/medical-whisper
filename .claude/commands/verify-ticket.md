Vérifie que le ticket **$ARGUMENTS** satisfait tous ses critères d'acceptation définis dans `BACKLOG.md`.

## Étapes

1. Lis `BACKLOG.md` — extrait les **Tâches** et la section **Acceptation** du ticket `$ARGUMENTS`.
2. Parcours le code correspondant dans `backend/app/` (et `frontend/src/`, `sdk/` si concernés).
3. Lance la suite depuis `backend/` : `.venv\Scripts\python.exe -m pytest`.
4. Si les services réels sont disponibles (`backend/.env` renseigné, GPU allumé), lance aussi
   `.venv\Scripts\python.exe -m pytest -m integration`.
5. Pour chaque critère d'acceptation, indique :
   - ✅ **Satisfait** — fichier:ligne de la preuve
   - ❌ **Non satisfait** — ce qui manque et correction minimale suggérée
6. Synthèse finale : ticket **DONE** ou liste des points bloquants.
