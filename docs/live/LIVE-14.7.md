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

## Résultats du rejeu du 2026-12-16 (LIVE-20.3)

Commit `cfc3ce3`, vrai Qwen3-Omni (Q4_K_M, RTX 6000 Ada), Piper HTTP, formulaire `consultation`,
5 passes. **22 scénarios réussis sur 30.** Essais manuels M1–M11 : pas encore faits.

| Scénario | Réussis | Constat |
|---|---|---|
| `collecte_recap_validation` | 4/5 | passe 1 : `llama-server` a coupé la connexion sans répondre, session close en `incomplet` |
| `correction_au_recap` | 5/5 | |
| `epellation` | 0/5 | aucune épellation demandée ; Omni écrit « Nyamien » au lieu de « Gnamien » |
| `barge_in` | 4/5 | passe 1 : pas d'`interrupted` ; la phrase qui coupe l'agent n'est jamais transcrite (5/5) |
| `toux` | 4/5 | passe 1 : un `interrupted` |
| `deconnexion` | 5/5 | |

- **Récitation du lexique :** 5 détectées et retranscrites, dans 3 scénarios différents. Aucun terme
  non prononcé dans les transcripts. Le rapport ne garde pas le formulaire complet : seuls les
  champs attendus ont été contrôlés.
- **Latence :** premier son 2,3 s en médiane après la fin de la phrase. Côté serveur, total p50
  2 345 ms et p95 4 916 ms (cible p50 : 700 ms), dont 1 687 ms p50 entre le transcript et le texte
  de l'agent.
- **Épellation :** un nom propre jugé « confiant » n'est volontairement pas épelé
  (`lexicon_check`, `orchestrator.py`). Le scénario et cette règle se contredisent : à trancher.
- **À examiner :** 5 erreurs asyncio « aclose(): asynchronous generator is already running ».

### Second rejeu du 2026-12-16 : relecture des noms

Décision : un nom de patient absent du lexique est relu avec ses lettres, confirmé, et épelé si la
réponse est « non ». Même montage, 5 passes : **28 scénarios réussis sur 30.** Le scénario
`epellation` a été réécrit pour suivre ce dialogue (relecture, « non », lettres, « oui », récap).

| Scénario | Réussis | Constat |
|---|---|---|
| `epellation` | 4/5 | passe 1 : « Oui, c'est bon » transcrit en lettres (« O, U, I, deux L… ») |
| `barge_in` | 4/5 | passe 2 : pas d'`interrupted` |
| les quatre autres | 5/5 | |

- **Corrigé :** « Non » transcrit « Nom du patient » (récitation d'un seul terme) est réécouté sans
  lexique.
- **Corrigé :** connexion coupée par `llama-server`. La connexion inactive est jetée après 2 s, et
  une requête fermée sans réponse est retentée une fois. Aucune coupure pendant ce rejeu.
- **Latence inchangée :** total serveur p50 2 404 ms, p95 4 171 ms.
- **Prénom gardé (ajouté après ce rejeu) :** seul le mot épelé est remplacé, « Nyamien Akissi » devient
  « Gnamien Akissi ». Épellation rejouée 5 fois : 2 réussites, avec le nom complet dans le dossier.
- **« Oui » après la relecture des lettres (corrigé ensuite) :** dans les 3 autres passes, « Oui, c'est
  bon » était transcrit « O, U, I, deux L… ». Cette réponse est maintenant écoutée avec la consigne
  normale, sans lexique ; si le médecin épelle à nouveau, la phrase est réécoutée en mode lettres.
  Épellation rejouée : 7 passes terminées, 7 réussites, dossier à « Gnamien Akissi ».
- **Reste :** une 8e passe a été coupée pendant la lecture du récapitulatif par une `AssertionError` de
  `websockets.legacy` (pong et audio envoyés en même temps), une fois sur tous les rejeux du jour.
  L'agent pose souvent une autre question juste avant de relire le nom.

### Dernier rejeu du 2026-12-16 : serveur `websockets-sansio`

Commit `e96335a`, 6 scénarios, 5 passes : **28 réussis sur 30**, aucune coupure WebSocket.

- `epellation` 5/5 (« Gnamien Akissi »), `barge_in` 3/5, les quatre autres 5/5.
- **`barge_in` :** 2 passes sans `interrupted`, déjà vu dans les rejeux précédents. Cause à chercher.
- **Latence en hausse :** total serveur p50 3 102 ms et p95 5 242 ms (2 404 et 4 171 ms au rejeu
  complet précédent). Cause inconnue : réseau, GPU ou changement de serveur WebSocket.

### Coupure de l'agent corrigée (2026-12-16)

`barge_in` 10/10, `toux` 10/10, les quatre autres scénarios 2/2 chacun : **28 réussis sur 28.**

- Le serveur surveille le médecin jusqu'à la fin estimée de la **lecture** de l'audio, et non plus
  jusqu'à la fin de son envoi.
- Seuil en durée (`BARGE_IN_MIN_VOICED_MS`, 280 ms) et non en nombre de trames : la toux du banc fait
  260 ms, « non » 320 ms.
- Le scénario `barge_in` pouvait parler avant la réponse de l'agent : il l'attend maintenant, et exige
  `interrupted` après sa phrase. Les scores d'avant (3/5, 4/5) ne sont donc pas comparables.
- **Phrase qui coupe l'agent :** scénario allongé et rejoué 10 fois : 10 coupures, 10 phrases
  transcrites, 10 réponses de l'agent. La fin est mal transcrite à chaque fois (« ce n'est pas A A »
  au lieu de « ce n'est pas ça ») ; cause inconnue, à réécouter.
- **Non vérifié :** l'écho sans casque (M5, M6), plus exposé qu'avant.

### Où passe le temps (mesure du 2026-12-16)

Backend en local, GPU Novita en Californie par le tunnel SSH. Médianes de 8 à 15 appels.

| Étape | Durée |
|---|---|
| Aller-retour réseau, connexion ouverte | 570 ms |
| Aller-retour réseau, connexion à rouvrir | 1 570 ms |
| Ouverture TCP vers la passerelle Novita, sans tunnel | 340 ms |
| Même requête `health` faite sur l'instance | moins de 1 ms |
| Transcription (audio de 4,2 s, lexique) | 1 160 ms ; 1 530 ms si la connexion est à rouvrir |
| Première phrase de la réponse | 950 ms |
| Extraction | 930 ms |
| GPU, sessions réelles : lecture de la consigne / écriture | 47 / 72 ms (p95 74 / 226 ms) |

- **Le réseau domine, pas le GPU.** Transcription puis réponse s'enchaînent : deux trajets complets.
- **Connexion jetée après 2 s** (`KEEPALIVE_S`, correctif du même jour) : elle est à rouvrir à presque
  chaque tour, soit environ 0,4 s de plus sur la transcription. Corrigé ensuite (`warm_transport.py`).
- L'audio joint à la réponse et l'extraction en parallèle ne changent presque rien.
- Limite : le test répète le même audio, déjà en cache sur le GPU ; d'où la ligne « sessions réelles »,
  tirée du journal de `llama-server`, qui n'isole pas l'encodage de l'audio.

**Après correction** (connexions gardées ouvertes, 6 scénarios × 5 passes, 30/30 réussis, aucune
reprise après coupure). Temps serveur, médiane (p95), en ms :

| Rejeu du 2026-12-16 | Transcription | Texte de la réponse | Total | Premier son |
|---|---|---|---|---|
| Avant le serveur WebSocket sansio | 578 (1 414) | 1 502 (3 388) | 2 404 (4 171) | 2 547 |
| Avec sansio | 670 (3 199) | 1 669 (3 371) | 3 102 (5 242) | 3 203 |
| Connexions gardées ouvertes | 95 (2 627) | 1 305 (2 207) | 1 975 (3 988) | 2 079 |

Un rejeu par configuration : l'écart entre les deux premiers reste inexpliqué. La cible de 700 ms
n'est pas atteinte, et les tours les plus lents restent proches de 4 s.
