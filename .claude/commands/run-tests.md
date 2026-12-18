Lance la suite de tests pytest du backend **voice-to-form** (Djeli).

Toujours depuis `backend/`, avec le Python du venv : `.venv\Scripts\python.exe -m pytest …`
(jamais le `python` global, qui n'a pas les dépendances).

## Argument `$ARGUMENTS` (optionnel)

| Valeur | Commande |
|--------|----------|
| *(vide)* ou `unit` | `.venv\Scripts\python.exe -m pytest` (les tests `integration` sont exclus par défaut) |
| `integration` | `.venv\Scripts\python.exe -m pytest -m integration` (services réels requis) |
| `all` | `.venv\Scripts\python.exe -m pytest -m "integration or not integration"` |
| `front` | dans `frontend/` : `npm run build` (tsc + vite, application et widget) |
| un nom de fichier ou un mot-clé | `.venv\Scripts\python.exe -m pytest tests/<fichier>` ou `-k <mot>` |

## Résumé

Sous PowerShell, la ligne de résumé de pytest est masquée : ajouter
`--junitxml=$env:TEMP\v2f_junit.xml`, puis lire `tests`, `failures`, `errors` et `skipped`
dans ce fichier, et lister les tests en échec.

Affiche : nombre passés / échoués / skippés, et la commande exacte utilisée.
