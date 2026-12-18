Implémente tous les tickets de l'EPIC **$ARGUMENTS** dans l'ordre défini dans `BACKLOG.md`.

## Étapes

1. Lis `BACKLOG.md` : trouve la section `# EPIC $ARGUMENTS` et la liste de ses tickets, dans l'ordre.
   Ignore ceux déjà marqués faits (✅).

Pour chaque ticket restant, dans l'ordre :

2. Implémente le ticket (mêmes règles que `/implement-ticket`).
3. Lance la suite depuis `backend/` : `.venv\Scripts\python.exe -m pytest` (et `npm run build` si le frontend a changé).
4. Si les tests échouent → corrige avant de passer au suivant.
5. Commit : `[TICKET-ID] <description courte>`.
6. Passe au ticket suivant de l'EPIC.

**Stop immédiat** si un ticket ne peut pas être complété (dépendance absente, erreur bloquante, décision qui revient à l'utilisateur) — signale clairement ce qui bloque avant de t'arrêter.

L'ordre conseillé entre EPICs est en fin de `BACKLOG.md` (« Ordre de développement conseillé »).
