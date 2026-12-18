Implémente le ticket **$ARGUMENTS** du fichier `BACKLOG.md`.

## Étapes

1. Lis `BACKLOG.md` — trouve la section du ticket `$ARGUMENTS`, note ses **Tâches**, critères d'**Acceptation** et dépendances.
2. Parcours le code concerné dans `backend/app/` (et `frontend/src/`, `sdk/` si besoin) pour comprendre l'état courant.
3. Implémente toutes les tâches en respectant la **clean architecture** du backend :
   - Python 3.11+, type hints partout, docstrings et commentaires en français
   - `ruff check .` propre (règles figées dans `backend/pyproject.toml`)
   - Secrets uniquement via `.env` / `Settings` (`app/infrastructure/config.py`) — jamais en dur
   - Données de santé : aucun audio ni transcript persisté, aucun texte dicté dans les journaux
4. Écris les tests `pytest` requis dans `backend/tests/` :
   - STT / TTS / LLM **simulés** (faux objets de `tests/fakes.py`) en tests unitaires
   - `@pytest.mark.integration` pour les vrais appels (skippés par défaut)
5. Lance la suite depuis `backend/` : `.venv\Scripts\python.exe -m pytest` — corrige jusqu'à ce que tout soit vert.
   Frontend touché : `npm run build` dans `frontend/`.
6. **Arrête-toi ici** — ne commence pas les tickets suivants.

## Rappels structurels (`backend/app/`)

| Couche | Rôle | Exemples |
|--------|------|----------|
| `domain/` | entités et règles pures, aucune dépendance | `entities.py`, `value_objects.py`, `errors.py` |
| `application/` | cas d'usage et ports (interfaces) | `live/orchestrator.py`, `forms/prompt_builder.py`, `ports/` |
| `infrastructure/` | adaptateurs : DB, LLM, STT, TTS, VAD, webhooks, config | `speech/omni.py`, `speech/sandwich.py`, `tts/piper_http.py` |
| `interface/` | FastAPI : routes REST, WebSocket, dépendances | `api/`, `ws/live.py`, `deps.py`, `main.py` |

Un test AST vérifie que `domain/` et `application/` n'importent pas l'infrastructure.
Nouvelle table ou colonne : migration Alembic (`alembic revision --autogenerate`), puis `alembic check`.

Message de commit attendu : `[$ARGUMENTS] <description courte en français>`
