# LIVE-14.7 — Rejouer les scénarios complets en mode Omni

But : vérifier que l'agent Omni (Silero → Qwen3-Omni → Piper) tient tous les scénarios d'une
vraie consultation avant de basculer la prod (DEP-14.8). Deux volets :

1. **Rejeu automatique** (`bench.scenarios`) : mêmes phrases enregistrées, rejouées à
   l'identique, avec des attentes vérifiées et la latence mesurée. Il sert aussi de test de
   non-régression après chaque réglage.
2. **Essais manuels sur les vrais postes** : ce qu'un fichier WAV ne peut pas reproduire
   (écho des haut-parleurs, micro réel, navigateur du médecin, coupure réseau).

## Prérequis

- Instance GPU Novita avec `llama-server` (Qwen3-Omni) démarré par
  `infra/gpu/start-llama-server.sh`, joignable par le tunnel SSH ou WireGuard (jamais exposé
  sur Internet).
- `backend/.env` du poste de test :

  ```
  SPEECH_AGENT=omni
  LLM_URL=http://127.0.0.1:8080/v1      # côté tunnel
  LLM_API_KEY=<clé de llama-server>
  AGENT_BACKEND=openai_compat
  EXTRACTOR_BACKEND=openai_compat
  CORRECTOR_BACKEND=openai_compat
  TTS_BACKEND=piper_http                # pas « piper » : il recharge la voix à chaque phrase (~6 s)
  PIPER_URL=http://127.0.0.1:5000
  ```

- Serveur Piper démarré (voix gardée en mémoire, ~0,3 s par phrase), depuis la racine du dépôt :

  ```powershell
  $env:PIPER_VOICE = "$PWD\backend\voices\fr_FR-siwis-medium.onnx"
  backend\.venv\Scripts\python.exe piper-server\server.py --host 127.0.0.1 --port 5000
  ```
- Un compte et le formulaire `consultation` : `python scripts/seed_dev.py` (affiche une clé API).
- Au démarrage, le backend doit journaliser `agent vocal=omni`. La console affiche alors
  « Écoute : détection de parole côté serveur (Silero) ».

## 1. Rejeu automatique

1. Copier `backend/bench/scenarios.example.json` vers `backend/bench/data/scenarios/scenarios.json`
   (dossier hors git).
2. Enregistrer à côté les WAV listés : la phrase à dire est dans le champ `texte`. Format :
   16 kHz, mono, 16 bits (`ffmpeg -i in.m4a -ar 16000 -ac 1 -sample_fmt s16 out.wav`). De vraies
   voix, plusieurs locuteurs, aucun patient réel.
3. Lancer depuis `backend/` :

   ```powershell
   $env:VTF_API_KEY = "<clé affichée par seed_dev.py>"
   .\.venv\Scripts\python.exe -m bench.scenarios --api http://localhost:8000 --form consultation `
       --scenarios bench/data/scenarios/scenarios.json --passes 5 --report bench/out/scenarios.json
   ```

   `--origin` doit figurer dans `CORS_ORIGINS` (par défaut `http://localhost:5173`).
4. Panne du GPU, à part (l'outil demande de couper `llama-server` au bon moment) :

   ```powershell
   .\.venv\Scripts\python.exe -m bench.scenarios --scenarios bench/data/scenarios/scenarios.json --only panne_gpu
   ```

Le rapport (`bench/out/scenarios.json`) donne pour chaque scénario les écarts, les transcripts
et le délai entre la fin de chaque phrase et le premier son de l'agent. Ce délai **inclut** le
silence de fin de phrase du VAD (`VAD_SILENCE_MS`, 900 ms par défaut).

| Scénario | Vérifie |
|---|---|
| `collecte_recap_validation` | collecte, récap lu, validation vocale → `termine`, champs justes |
| `correction_au_recap` | une correction dite au récap remplace la valeur, nouveau récap |
| `epellation` | demande d'épellation, pauses de 1,5 s entre lettres non coupées |
| `barge_in` | parler pendant que l'agent parle → `interrupted` |
| `toux` | une toux brève ne produit aucun transcript ni coupure |
| `deconnexion` | coupure brutale en collecte : rien d'enregistré, le serveur reste sain |
| `panne_gpu` (manuel) | message de secours parlé, session close en `incomplet` |

## 2. Essais manuels sur les vrais postes

Console live (`/console`), navigateur et matériel des médecins. Cocher et noter les écarts.

| # | Scénario | Comment | Attendu | OK ? | Notes |
|---|---|---|---|---|---|
| M1 | Collecte complète | Dicter une consultation entière | Formulaire rempli, récap, « oui c'est bon » → terminé | ☐ | |
| M2 | Correction | Au récap : « non, il a 52 ans » | Valeur corrigée, nouveau récap | ☐ | |
| M3 | Épellation | Nom rare, épeler lettre par lettre | Pas de coupure entre les lettres | ☐ | |
| M4 | Barge-in | Couper l'agent au milieu d'une phrase | L'agent se tait tout de suite | ☐ | |
| M5 | **Écho, haut-parleurs** | Sans casque, volume normal, laisser l'agent parler | Aucune coupure de l'agent par sa propre voix | ☐ | |
| M6 | Écho, volume fort | Même chose, volume au maximum | Idem, ou noter le seuil | ☐ | |
| M7 | Toux, bruit | Tousser, bruit de chaise, porte | Pas de transcript parasite | ☐ | |
| M8 | Silence long | Réfléchir 5 s en pleine phrase | Pas de réponse inventée | ☐ | |
| M9 | Déconnexion | Fermer l'onglet en collecte, puis relancer | Nouvelle session normale | ☐ | |
| M10 | Réseau instable | Couper le Wi-Fi 5 s | Message d'erreur clair, pas de blocage | ☐ | |
| M11 | Panne GPU | Couper `llama-server` en collecte | Message de secours parlé, session `incomplet` | ☐ | |

Postes testés : (navigateur, version, micro, casque ou haut-parleurs)

-
-

## Critères d'acceptation (DEC-13.4)

Les seuils restent à fixer avec l'équipe. Les mesures de ce ticket les alimentent :

| Mesure | Source | Résultat |
|---|---|---|
| Coupure de parole et validation vocale fonctionnent dans tous les scénarios | rejeu + M1–M4 | |
| Premier son après la fin de la phrase (médiane) | `premier_son_median_ms` du rapport | |
| Champs justes dans le formulaire final | `champs` des scénarios | |
| Aucune coupure par écho | M5, M6 | |

Rappel : ces scénarios utilisent de vraies voix. Les phrases en voix de synthèse du banc
(`bench/data/heldout/`) ne suffisent pas pour juger la reconnaissance.
