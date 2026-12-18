# Backlog — Voice-to-Form **Live Sandwich** (v3)

> **Architecture : sandwich temps réel** (STT streaming → agent + extracteur → TTS), pas de speech-to-speech.
> Choix dicté par le **français** : un modèle S2S anglais-only (PersonaPlex) ne convenait pas.
> Le sandwich permet le FR de bout en bout tout en gardant une **conversation live**.
>
> Le v2 (PersonaPlex / S2S) est archivé dans `docs/BACKLOG_v2_personaplex_archive.md`.
> Transport et pattern de streaming **inspirés de la doc LangChain voice-agent** (RunnableGenerator,
> producteur-consommateur async, mémoire par thread_id).

---

## Architecture cible

```
                         WebSocket (audio Opus/PCM, full-duplex applicatif)
   Client ──audio────────▶┌──────────────────────────────────────────────┐
                          │  STT live : WhisperLive (faster-whisper       │
                          │  large-v3, langue=fr, hotwords médicaux)      │
                          │     │ transcripts partiels + finaux + conf/mot │
                          │     ├───────────────┬──────────────────────────┤
                          │     ▼               ▼                          │
                          │  AGENT (LLM rapide)   EXTRACTEUR (LLM précis)  │
                          │  mène le dialogue,    lit le transcript,        │
                          │  relance, confirme    remplit form_state JSON   │
                          │     │ texte réponse        │ {valeur, confiance} │
                          │     ▼                       ▼ (→ client)        │
                          │  TTS : Piper (voix FR, local)                  │
   Client ◀──audio────────└──────────────────────────────────────────────┘
```

### Pourquoi deux LLM (clean separation)
- **Agent** = conversation : décide quoi demander, relance sur un champ manquant, confirme, clôt. Optimisé **latence** (petit modèle rapide).
- **Extracteur** = structuration : lit le transcript en continu, produit le formulaire validé Pydantic avec confiance par champ. Optimisé **précision** (modèle plus capable, appels debounced).
- Les deux dérivent d'une **seule `FormDefinition`** (DRY) : un `prompt_builder` génère et les instructions de l'agent et le schéma d'extraction.

---

## Nature & décisions actées

- **Service B2B**, hébergé séparément, **consommé par les backends clients** via API ; le front client ouvre le WS avec un **jeton éphémère** (clé API jamais exposée au navigateur).
- **STT :** WhisperLive (faster-whisper **large-v3**), `language=fr`, **hotwords** = lexique médical, scores de confiance par mot exploités.
- **Agent LLM :** modèle rapide (latence) ; **Extracteur LLM :** modèle précis (sortie structurée). Tous deux via un port, fournisseur configurable (Ollama Cloud ou autre).
- **TTS :** Piper local, voix FR (gratuit, rapide). *Pas de streaming token-audio : on synthétise par phrase/segment court.*
- **Transport :** WebSocket full-duplex applicatif, pipeline async par événements (inspiré doc LangChain).
- **Multi-langue :** `langue ∈ {en, fr}` portée par **compte** (surchargeable par formulaire) ; FR prioritaire.
- **Front :** React + TS (Vite) pour le portail Admin. **Back :** FastAPI async. **DB :** PostgreSQL. **Cache/sessions :** Redis. **Orchestration :** docker-compose (profils dev/prod).
- **Clés API en base** (hachées). Formulaires **dynamiques par compte**.
- **Dev sans GPU :** WhisperLive tourne en CPU (modèle `small`/`base` en dev) ou via **stub STT** ; large-v3 GPU en prod.

### Stack figée
FastAPI · SQLAlchemy 2.0 async · Alembic · PostgreSQL 16 · Redis 7 · WhisperLive (faster-whisper) ·
Piper · 2× LLM (agent/extracteur) · React + TS + Vite · Caddy (TLS) · Docker Compose.

---

## Conventions de travail

- **Clean Architecture** : `domain` ← `application (ports)` ← `infrastructure (adapters)` ← `interface`. Dépendances vers l'intérieur uniquement.
- **SOLID / DRY** : un cas d'usage = une classe ; chaque dépendance externe (STT, TTS, LLM, repos) derrière un **port** (Protocol) ; persona + schéma d'extraction dérivés d'une seule `FormDefinition`.
- **Python 3.11+**, type hints, docstrings FR, `ruff` + `black`.
- **Secrets** via `.env` / docker secrets (`pydantic-settings`), jamais en dur.
- **Sécurité d'abord** : clés hachées, jetons courts, TLS, non-persistance des données de santé.
- **Tests** : chaque ticket backend livre ≥ 1 test `pytest` vert. STT/TTS/LLM **mockés** via leur port ; appels réels en tests `integration` (skippés sans GPU/clé).
- **API versionnée** (`/v1`), erreurs homogènes `{erreur, detail}`.
- **DoD** : tourne en profil `dev`, tests verts, ticket documenté, **bout-en-bout testable dès l'EPIC 7**.

---

## Arborescence cible

```
voice-to-form/
├── docker-compose.yml           # profils dev (stt CPU/stub) / prod (GPU)
├── ARCHITECTURE.md
├── .env.example
├── infra/Caddyfile
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini
│   └── app/
│       ├── domain/              # entities, value_objects, errors
│       ├── application/         # ports/ + cas d'usage (accounts, forms, integration, live)
│       ├── infrastructure/      # db, stt (whisperlive→serveur en ligne + stub), tts (piper), llm (agent/extracteur), security, cache
│       └── interface/           # api/ (admin, integration), ws/ (live), deps, main
├── frontend/                    # React + TS + Vite (portail Admin + console test live)
│   └── src/{api,components,pages,features}
└── sdk/                         # SDK client (TS + Python) + exemples d'intégration
```

---

## Carte des EPICs

| EPIC | Thème | Dépend de |
|------|-------|-----------|
| 0 | Socle & Clean Architecture + docker-compose | — |
| 1 | Domaine & persistance (Postgres, clés en DB, formulaires) | 0 |
| 2 | Sécurité & Auth Admin | 1 |
| 3 | Admin : comptes, clés API, langue, persona | 2 |
| 4 | Constructeur de formulaires dynamiques + dérivation DRY | 3 |
| 5 | API d'intégration cliente (jeton éphémère) + SDK + doc | 3 |
| 6 | Briques voix : STT (WhisperLive) · TTS (Piper) · LLM agent+extracteur | 0 |
| 7 | Orchestration live WebSocket (pipeline async sandwich) | 5, 6 |
| 8 | Extraction structurée temps réel (form_state) | 4, 7 |
| 9 | Frontend React Admin (+ console de test live) | 3, 4, 7 |
| 10 | Sécurité santé, conformité & observabilité | 7, 8 |
| 11 | Déploiement, GPU prod & DX (< 30 min) | tous |
| 12 | LLM hébergé sur GPU Novita (sortie d'Ollama Cloud, Whisper gardé) | 6, 8 |
| 13 | Banc d'essai & décision Whisper → Omni | 12 |
| 14 | Silero VAD + adapter `omni` (sans Whisper) | 13 (Go) |
| 15 | Correction finale (collecte → correction → récap → final) | 8 |
| 16 | Intégration par webhook signé | 15 |
| 17 | Questions de l'agent aux pauses & épellation | 15 |
| 18 | Vocabulaire médical & noms ivoiriens (lexique, phonétique) | 17 |
| 19 | Innovations : réécoute, lexique par médecin, alertes de cohérence | 15, 17, 18 |
| 20 | Fondations live & **console de démo** | 14 |
| 21 | Voix d'Abidjan : corpus de comédiens & synthèse affinée | 20 |
| 22 | Moteur de conversation duplex (interruption, fin de tour, acquiescements, mode discret) | 20 |
| 23 | Trois modes (ambiant, guidé, dictée), PWA, fil de preuve | 21, 22 |
| 24 | Plateforme API multi-clients : API v1, portail développeurs, widget, FHIR | 20 |
| 25 | Conformité, hébergement régional, pilotes & lancement | 23, 24 |

> **Plan 2027 (EPICs 20–25)** : voir le doc « Djeli — Plan d'update 2027 » et le design lab. Décisions du 2026-12-13 : **plateforme API d'abord**, **la console sert de démo**, pas de travail sur les prix, on garde l'instance GPU actuelle (données fictives seulement).

> **Chemin critique vers une démo live :** 0 → 1 → 6 → 5 → 7 → 8 (STT en CPU/stub, sans GPU).

---

# EPIC 0 — Socle & Clean Architecture

### CORE-0.1 — Squelette Clean Architecture
**But :** poser les 4 couches + règle de dépendance.
**Tâches :** créer `domain/`, `application/ports`, `infrastructure/`, `interface/` ; `main.py` FastAPI + `GET /health` ; `deps.py` (composition root) ; lint/format/CI.
**Acceptation :** `/health` → 200 ; test vérifie que `domain` n'importe ni FastAPI ni SQLAlchemy.
**Test :** `test_health`, `test_dependency_rule`.

### CORE-0.2 — Configuration 12-factor
**Tâches :** `infrastructure/config.py` (pydantic-settings) : `database_url`, `redis_url`, `stt_backend` (whisperlive|stub), `whisperlive_url`, `whisper_model`, `stt_language`, `tts_voice_path`, `llm_agent_*`, `llm_extractor_*`, `jwt_secret`, `admin_*`, `default_language`, `cors_origins`. `.env.example` complet.
**Acceptation :** secret manquant → erreur claire au boot.

### CORE-0.3 — docker-compose dev/prod
**Tâches :** services `backend, frontend, db, redis, piper, proxy` ; profils `dev` (STT stub) / `voice`+`prod` (STT = WhisperLive en ligne, LLM = Ollama Cloud) ; healthchecks ; service `migrate` one-shot.
**Acceptation :** `docker compose --profile dev up` démarre back+front+db+redis ; `/health` vert.

---

# EPIC 1 — Domaine & persistance

### DATA-1.1 — Entités & value objects
**Tâches :** `Account` (nom, email, **langue**, persona, actif), `ApiKey` (hachée), `FormDefinition` (slug, version, langue?, titre, statut), `FormField` (name, label, type, required, enum_values, description), `LiveSession`, `FormState`, `UsageRecord`. VO : `Language(en|fr)`, `Confidence`, `FieldType`. Aucune dépendance infra.
**Acceptation :** invariants validés (enum sans valeurs → erreur domaine).

### DATA-1.2 — Ports de repository
**Tâches :** Protocols `AccountRepo, ApiKeyRepo, FormRepo, SessionRepo, UsageRepo` (async, typés) + fake in-memory pour tests.

### DATA-1.3 — PostgreSQL + SQLAlchemy 2.0 async + Alembic
**Tâches :** modèles `db/models.py`, impl repos, migration initiale, `migrate` dans compose.
**Acceptation :** `alembic upgrade head` crée le schéma ; CRUD compte OK.
**Test :** repos contre Postgres de test (parité avec le fake).

### DATA-1.4 — Clés API en base (hachées)
**Tâches :** génération `token_urlsafe`, hachage (préfixe indexé + hash), affichage clair 1×, vérification, révocation, rotation (N clés actives).
**Acceptation :** clé révoquée refusée ; rotation sans coupure.

---

# EPIC 2 — Sécurité & Auth Admin

### SEC-2.1 — Auth admin
**Tâches :** mot de passe **argon2** ; session **JWT** (access court + refresh) ; `require_admin`.
**Acceptation :** mauvais mdp → 401 ; session expirée → 401.

### SEC-2.2 — Garde-fous edge
**Tâches :** rate-limit (Redis) par IP/clé ; CORS par compte ; en-têtes sécurité (HSTS, CSP) ; erreurs homogènes (400/401/403/404/409/422/429/503).
**Acceptation :** quota dépassé → 429 ; origine non autorisée bloquée.

---

# EPIC 3 — Admin : comptes, clés, langue, persona

### ADM-3.1 — CRUD comptes + langue par compte
**Tâches :** `CreateAccount/UpdateAccount/SetLanguage/Deactivate` ; route `/admin/api/comptes` ; `langue ∈ {en, fr}`.
**Acceptation :** créer compte FR et EN ; la langue conditionne STT (WhisperLive `fr`), persona agent et TTS.

### ADM-3.2 — Gestion des clés API (UI + REST)
**Tâches :** générer/lister(masquées)/révoquer ; clair 1× ; multi-clés.
**Acceptation :** rotation/révocation immédiates sur `/v1`.

### ADM-3.3 — Persona de l'agent par compte
**Tâches :** text-prompt persona (rôle/ton de l'agent conversationnel), cohérent avec la langue. (Pas de voice-prompt : la voix vient de Piper, choix de voix FR par compte.)
**Acceptation :** un compte FR « assistant clinique » et un EN « front-desk » produisent des dialogues distincts.

---

# EPIC 4 — Constructeur de formulaires dynamiques

### FORM-4.1 — Modèle de formulaire dynamique
**Tâches :** `FormDefinition` + `FormField` persistés ; types (`string,text,date,int,enum,bool`) ; `required`, `enum_values`, `description`, langue optionnelle (override compte) ; versionnage + statut draft/published.
**Acceptation :** créer « consultation » FR et « rapport_chirurgie » FR pour deux comptes ; isolation par compte.
**Test :** CRUD + validation (enum sans valeurs rejeté).

### FORM-4.2 — Dérivation persona + schéma d'extraction (DRY)
**Tâches :** `prompt_builder` unique produisant depuis une `FormDefinition` : (a) **instructions agent** (« demande les champs requis manquants, en langue X, un à la fois ») et (b) **schéma d'extraction plat** (champ → type interne) pour l'extracteur. Inclut la liste de **hotwords** (labels/jargon) transmise à WhisperLive.
**Acceptation :** modifier un champ change agent, schéma ET hotwords sans double saisie.
**Test :** un formulaire → trois sorties cohérentes.

### FORM-4.3 — Endpoints de découverte
**Tâches :** `GET /v1/integration/forms` + `GET /v1/integration/forms/{form_id}` (JSON Schema), **scopés au compte**.
**Acceptation :** 200 correct ; 404 si inconnu.

---

# EPIC 5 — API d'intégration cliente (jeton éphémère) + SDK

### INT-5.1 — Démarrage de session live (server-to-server)
**Tâches :** `POST /v1/integration/sessions` (`X-API-Key`, body `{form_id}`) → crée `LiveSession`, **mint JWT éphémère** (TTL ~60 s, `aud=session_id`, usage unique) → `{session_id, ws_url, token, language, form_schema, expires_at}`. Port `EphemeralTokenPort`.
**Acceptation :** token valide ouvre le WS ; expiré/rejoué refusé.

### INT-5.2 — Récupération du résultat
**Tâches :** `GET /v1/integration/sessions/{id}/result` (server-to-server) → formulaire final + statut. Rétention courte, **sans audio**.
**Acceptation :** backend client récupère le formulaire ; 404 si expiré.

### INT-5.3 — SDK client + doc (< 30 min)
**Tâches :** `sdk/` : SDK serveur (TS + Python : `createSession`, `getResult`) + helper frontend (ouverture WS, capture micro PCM, réception `form_state`/audio/transcript). README « intégrer en 4 appels » + exemple end-to-end.
**Acceptation :** suivre le README intègre une app démo de bout en bout.

---

# EPIC 6 — Briques voix (STT · TTS · LLM)

> **État :** socle v3 **livré** — ports `SttStreamPort`/`TtsPort` (`application/ports/{stt,tts}.py`),
> adapters **stub** (STT/TTS) + **WhisperLive** + **Piper**, composition **sandwich**
> (`infrastructure/speech/sandwich.py`) branchée sur l'orchestrateur via `SpeechAgentPort`
> (`SPEECH_AGENT=sandwich`). Config migrée v2→v3 (additive, rétro-compatible). **Hotwords du
> formulaire → STT livrés** (FORM-4.2 : `build_hotwords` dérive labels+enum de la `FormDefinition`,
> passés par session via `SpeechAgentPort.open(..., hotwords=)` → WhisperLive). Restent à finaliser :
> réglage VAD réel, et validation `integration` GPU.

### VOX-6.1 — Port `SttStreamPort` + adapter WhisperLive
**But :** STT streaming abstrait, implémenté par WhisperLive.
**Tâches :** port `open(language, hotwords)`, `send_audio(frame)`, `receive() -> {partial|final|endpoint, text, stable?, words[conf]}`, `close()`. Adapter client WebSocket vers le serveur WhisperLive en ligne de l'équipe (`ws://srv-team-ia:9300`), mapping des segments (partiels/finaux + `probability` par mot). Config `language=fr`, `hotwords` du formulaire. **Latence (LIVE-7.4) :** activer le **VAD/endpointing** (`vad_silence_ms`, `vad_min_chunk_ms`) et émettre un événement **`endpoint`** (fin de parole) + un drapeau **`stable`** sur les partiels fiables (`partial_confidence_min`), distincts du final. **Garder `large-v3`** (précision médicale, pas de turbo/distil).
**Acceptation :** un flux audio FR produit partiels (dont stables) + un `endpoint` puis le final, avec confiances.
**Test :** `integration` contre WhisperLive (skippé sans serveur) ; unit avec faux flux.

### VOX-6.2 — Stub STT (dev sans GPU)
**Tâches :** `infrastructure/stt/stub.py` : transcripts **scriptés** déterministes (scénario), même interface que le port.
**Acceptation :** pipeline live complet tourne en `dev` avec le stub.
**Test :** scénario « champ manquant → question → réponse → complété ».

### VOX-6.3 — Port `TtsPort` + adapter Piper
**Tâches :** `synthetiser(texte, voix) -> bytes WAV` ; voix FR chargée **une fois** (warm). **TTS pipeliné (LIVE-7.4) :** synthèse **par phrase**, alimentée par le segmenteur (`application/live/segmenter.py`) via une **file** — on joue la 1ʳᵉ phrase pendant que l'agent génère la suite (`tts_sentence_chunking`).
**Acceptation :** `synthetiser("bonjour")` → WAV FR non vide ; un texte multi-phrases produit le **1er son avant** la fin de génération (cible time-to-first-audio §5).
**Test :** en-tête RIFF/WAVE ; segmenteur → phrases (cf. `test_segmenter`).

### VOX-6.4 — Port `LlmPort` + clients agent & extracteur
**Tâches :** `get_agent_llm()` (rapide) et `get_extractor_llm()` (précis) ; fournisseur configurable (Ollama Cloud par défaut). `with_structured_output` pour l'extracteur. **Latence (LIVE-7.4) :** `repondre` en **streaming** (`AsyncIterator[str]`) pour alimenter le segmenteur ; **`max_tokens` borné** (`agent_max_tokens`, agent concis) ; **prompt caching** du préfixe stable (système + schéma) quand le fournisseur le supporte (`prompt_cache`).
**Acceptation :** agent répond court et **en flux** ; extracteur renvoie une structure valide.
**Test :** `integration` skippé sans clé ; unit mockés.

---

# EPIC 7 — Orchestration live WebSocket (pipeline sandwich)

### LIVE-7.1 — Endpoint WS authentifié
**Tâches :** `interface/ws/live.py` : `GET /v1/live/{session_id}` (WebSocket) ; valide **jeton éphémère** + `Origin` ; charge compte/persona/langue/form_def/hotwords.
**Acceptation :** sans jeton valide → fermeture 4401 ; sinon session ouverte.

### LIVE-7.2 — Pipeline async sandwich (cas d'usage `RunLiveDialogue`)
**Tâches :** pont bidirectionnel inspiré de la doc LangChain :
- audio client → `SttStreamPort` ;
- sur **transcript final** → **agent** (réponse, streamée) → `TtsPort` → audio au client ;
- transcript (partiel+final) → **extracteur** (debounced) → `form_state` au client ;
- messages de contrôle (`transcript`, `form_state`, `agent_text`, `backchannel`, `interrupted`, `final`, `error`) ; **chevauchement** (extraction + STT final pendant que l'agent parle) ; **annulation** propre sur barge-in ; backpressure et latence maîtrisées.
**Acceptation :** on parle, l'agent répond en voix FR, le `form_state` se met à jour ; pas de coupure ; une reprise de parole coupe l'agent.
**Test :** intégration avec stub STT + LLM mockés (cf. `test_orchestrator`, `test_orchestrator_latency`).

### LIVE-7.3 — État de session & cycle de vie
**Tâches :** registre sessions (Redis) pour TTL/jetons/multi-worker ; **warm-up modèles au `lifespan`** + connexions WhisperLive/Piper persistantes (latence) ; fermeture propre (timeout, déconnexion, complétion).
**Acceptation :** session expirée/déconnectée nettoyée ; pas de fuite de connexions ; 1er tour non pénalisé par un cold start.

### LIVE-7.4 — Optimisations de latence *(transverse, cf. ARCHITECTURE §5)*
**But :** ramener le tour ressenti de ~3–5 s à **~1,5–2,5 s** (réel + perçu), via des primitives infra-indépendantes.
**Tâches :**
- **Déclenchement spéculatif :** sur `endpoint` (VAD) + meilleur **partiel stable**, lancer agent + extracteur sans attendre le final ; le final **ré-extrait** (fusion idempotente). Réglages `speculative_trigger`, `vad_silence_ms`, `partial_confidence_min`.
- **Segmenteur de phrases → TTS pipeliné** (`application/live/segmenter.py`) : `iter_sentences`/`aiter_sentences` entre le streaming agent et la file TTS.
- **Backchannel** (`backchannel`, `backchannel_text`) : accusé immédiat à l'`endpoint`.
- **Barge-in** (`application/live/turn_control.py`, `barge_in`) : annulation propre de la sortie agent+TTS sur reprise de parole.
- **Métriques par étape** : `endpoint_to_first_audio_ms`, `backchannel_latency_ms` (cf. `LIVE_LATENCY_METRICS`, OBS-10.2).
**Acceptation :** scénario stub « endpoint → backchannel → réponse par phrases → barge-in annule » ; cibles §5 instrumentées.
**Test :** `test_segmenter`, `test_turn_control`, `test_speech_events`, `test_orchestrator_latency` (verts).
**Note :** les primitives sont déjà livrées et branchées sur l'orchestrateur ; les adapters STT WhisperLive (`endpoint`/`stable`) et TTS Piper (file par phrase) finalisent le levier à l'EPIC 6.

---

# EPIC 8 — Extraction structurée temps réel

### EXTR-8.1 — Port `FormExtractorPort` + impl LLM
**Tâches :** `update(transcript, form_def, partiel) -> FormState` ; sortie structurée plate dérivée du `prompt_builder` ; reconstruction `{valeur, confiance}` ; **fusion** sans écraser le confiant. Exploiter les confiances par mot de WhisperLive comme signal.
**Acceptation :** sur transcript d'exemple, formulaire valide ; complétion progressive correcte.
**Test :** structure + fusion (LLM mocké).

### EXTR-8.2 — Boucle incrémentale & fin de session
**Tâches :** extraction **debounced** ; émission `form_state` au client ; détection « tous requis confiants » → signal de clôture à l'agent ; garde-fou anti-boucle (abandon d'un champ après N relances) ; **coordination agent↔extracteur** (l'agent relance sur les champs que l'extracteur signale manquants).
**Acceptation :** `form_state` < 1–2 s après énoncé ; session conclut quand requis complets.
**Test :** scénario multi-tours complet (stub + extracteur mocké).

---

# EPIC 9 — Frontend React Admin

### UI-9.1 — Socle React + TS + Vite + auth
**Tâches :** projet Vite TS, client API typé, routage, login (JWT), garde de routes.
**Acceptation :** login → dashboard ; 401 redirige.

### UI-9.2 — Comptes, clés, langue, persona
**Tâches :** CRUD comptes (sélecteur langue en/fr), gestion clés (1×, révocation), édition persona + choix voix FR Piper.
**Acceptation :** login → créer compte FR → générer clé → configurer persona.

### UI-9.3 — Constructeur de formulaires
**Tâches :** form builder (type, requis, enum, description, langue, hotwords) ; brouillon/publication ; aperçu schéma.
**Acceptation :** créer et publier un formulaire pour un compte.

### UI-9.4 — Tableau de bord usage + **console de test live**
**Tâches :** métriques par compte ; **console** qui ouvre une vraie session live (micro → WS), affiche transcript (partiel/final), `form_state` en direct et joue l'audio de l'agent.
**Acceptation :** lancer une session de test, voir le formulaire se remplir et entendre l'agent.

---

# EPIC 10 — Sécurité santé, conformité & observabilité

### OBS-10.1 — Non-persistance des données de santé
**Tâches :** audio + transcript **non persistés** par défaut (mémoire) ; option chiffrée + TTL court + opt-in ; logs **sans** contenu clinique (attention au log level de WhisperLive qui peut écrire le transcript).
**Acceptation :** audit : aucune donnée clinique en base/logs.

### OBS-10.2 — Observabilité & latence
**Tâches :** logs structurés (corrélation `session_id`), métriques (connexion WS, latence STT partiel/final, **`endpoint_to_first_audio_ms`**, **`backchannel_latency_ms`**, délai `form_state`, compteur `barge_in`, taux d'abandon de champ). Référence des noms : `LIVE_LATENCY_METRICS` (`observability/metrics.py`). **Garde-fou de non-régression** : alerter si une métrique dépasse durablement la cible §5.
**Acceptation :** dashboard latence reflète les cibles d'`ARCHITECTURE.md §5` (réel + perçu).

---

# EPIC 11 — Déploiement, GPU prod & DX

### DEP-11.1 — Profil prod + GPU
**Tâches :** STT = serveur WhisperLive **en ligne de l'équipe** (`ws://srv-team-ia:9300`, large-v3) ; `proxy` Caddy (TLS, validation Origin WS) ; secrets prod.
**Acceptation :** `docker compose --profile prod up` sert en TLS, STT via le serveur en ligne.

### DEP-11.2 — Runbook & DX
**Tâches :** README exploitation (dev CPU/stub vs prod GPU), migration, sauvegarde DB, rotation secrets, checklist d'intégration cliente.
**Acceptation :** intégrateur opérationnel en < 30 min.

---

> **EPICs 12–19 : migration architecture Qwen3** (source : `Voice-to-Form Live passage à l'architecture Qwen3.md`, planning et calendrier : `PLANNING_QWEN3.md`). Préalable : Lot 0 du planning (commit du travail en cours, démarches hébergement/corpus).

# EPIC 12 — LLM hébergé sur GPU Novita (sortie d'Ollama Cloud, Whisper gardé)

**Objectif :** le transcript ne quitte plus nos machines. Pas de risque pour la reconnaissance, puisque WhisperLive reste le STT.
**Dépend de :** Lot 0.

### INF-12.1 — Instance GPU et `llama-server`
**Tâches :** L40S 48 Go en Europe ; image CUDA ; llama.cpp compilé en CUDA ; GGUF Qwen3-Omni-30B-A3B Q4_K_M et mmproj Q8_0 ; `llama-server --parallel 3 -c 36864 --host 127.0.0.1 --api-key …`. Script ou runbook dans `infra/gpu/` (provisionnement, démarrage, arrêt).
**Acceptation :** un `curl` local envoie un fichier WAV et reçoit une réponse texte ; un test d'extraction JSON avec `response_format` répond.
**Livrable :** `infra/gpu/README.md` et `infra/gpu/start-llama-server.sh`.

### INF-12.2 — Lien sécurisé serveur CPU ↔ GPU
**Tâches :** tunnel SSH (dev) ou WireGuard (prod) ; ajout de `LLM_URL` et `LLM_API_KEY` à `config.py` et `.env.example` ; aucun port public côté GPU.
**Acceptation :** le backend atteint `/v1/models` par le tunnel ; un scan externe ne voit pas le port.

### VOX-12.3 — Agent `OpenAICompatStreamingReply`
**Tâches :** `infrastructure/speech/reply.py` : nouvelle classe qui implémente `ReplyProvider` en streaming SSE (API OpenAI, `httpx`) ; `agent_backend: Literal["scripted","ollama","openai_compat"]` ; câblage dans `speech/factory.py`. `OllamaStreamingReply` reste en place.
**Acceptation :** dialogue sandwich complet avec `AGENT_BACKEND=openai_compat`.
**Test :** `test_reply_openai_compat.py` (flux SSE simulé, annulation au barge-in, erreur réseau).

### EXTR-12.4 — Extracteur `OpenAICompatFlatExtractor`
**Tâches :** `infrastructure/extraction/openai_flat_extractor.py` : même schéma plat que `OllamaFlatExtractor`, `response_format={"type":"json_schema",…}`, température 0 ; `extractor_backend` reçoit la valeur `openai_compat`.
**Acceptation :** `test_form_extractor` reste vert ; extraction réelle valide sur `consultation_v1`.
**Test :** `test_openai_flat_extractor.py` (JSON valide, JSON invalide ignoré sans crash, fusion préservée).

### LIVE-12.5 — Panne du GPU
**Tâches :** délai d'attente et détection d'erreur dans les adapters ; message de secours parlé ; session marquée `incomplet` ; métrique `llm_unavailable_total`.
**Acceptation :** GPU coupé en pleine session : l'agent prévient, la session se ferme proprement.
**Test :** fake LLM qui lève une exception dans `test_orchestrator`.

**Fin d'EPIC :** `.env` dev = `AGENT_BACKEND=openai_compat`, `EXTRACTOR_BACKEND=openai_compat`, `STT_BACKEND=whisperlive`.

---

# EPIC 13 — Banc d'essai et décision Whisper → Omni

**Objectif :** mesurer avant de remplacer. **Dépend de :** 12.1 (GPU), 0.4 (corpus).

### BENCH-13.1 — Jeu de test et outil de mesure
**Tâches :** 30 à 50 phrases enregistrées par de vraies voix (noms ivoiriens, médicaments, dates, chiffres, nouchi), avec transcription et champs attendus ; rangées à part (`tests/bench/data/`, **hors git** si voix réelles) ; script `scripts/bench/run_bench.py` : WER global, taux de noms et médicaments reconnus, champs corrects, validité JSON, latence du premier son ; 5 passages minimum, sortie CSV.
**Acceptation :** le script tourne de bout en bout sur l'architecture actuelle.

### BENCH-13.2 — Point de référence actuel
**Tâches :** mesurer WhisperLive avec hotwords et l'extracteur actuel. Résultats dans `docs/bench/baseline.md`.

### BENCH-13.3 — Omni comme oreille, hors produit
**Tâches :** même jeu de phrases envoyé à Omni avec la consigne de transcription et le lexique du formulaire ; comparaison ligne à ligne.
**Livrable :** `docs/bench/omni_vs_whisper.md`.

### DEC-13.4 — Go / No-Go
**Tâches :** fixer les seuils avec l'équipe (tableau « Mesures avant de basculer ») ; décider aussi des partiels (transcript phrase par phrase, ou WhisperLive gardé pour l'affichage).
**Si No-Go :** l'EPIC 14 est reporté, et la piste B continue sur Whisper.

---

# EPIC 14 — Silero VAD et adapter `omni` (sans Whisper)

**Dépend de :** Go de l'EPIC 13. Tout est placé derrière `SPEECH_AGENT=omni` ; `sandwich` reste la valeur par défaut.

### VOX-14.1 — Utilitaire audio commun
**Tâches :** extraire le rééchantillonnage 24 kHz → 16 kHz de `stt/whisperlive.py` vers `infrastructure/audio/resample.py` ; `whisperlive.py` l'importe.
**Test :** les tests WhisperLive actuels restent verts ; nouveau test du rééchantillonnage.

### VOX-14.2 — Port `vad` et adapter Silero
**Tâches :** `application/ports/vad.py` (événements `speech_start`, `speech_end`, `short_silence`) ; `infrastructure/vad/silero.py` (onnxruntime, ONNX 2,3 Mo) ; réglages `VAD_SILENCE_MS=900`, `VAD_MIN_SPEECH_MS=380` ; seuil modifiable à chaud (pour l'épellation à 1,5 s).
**Test :** `test_silero_vad.py` sur des fixtures PCM (silence, toux courte, phrase).

### VOX-14.3 — `OmniTranscriber`
**Tâches :** `infrastructure/stt/omni_transcriber.py` : audio de la phrase en WAV base64 vers `llama-server` ; la consigne de transcription inclut le lexique issu de `prompt_builder.py` (le lexique remplace les hotwords).
**Test :** fake HTTP ; vérifier que le lexique du formulaire est bien dans la consigne.

### VOX-14.4 — Réponse avec audio joint
**Tâches :** option de `OpenAICompatStreamingReply` qui joint l'audio de la phrase au message utilisateur.
**Test :** forme de la requête.

### VOX-14.5 — `OmniSpeechAgent`
**Tâches :** `infrastructure/speech/omni.py` : Silero → (transcription + réponse) → Piper. Il émet les mêmes événements que `sandwich.py` (`Transcript`, `SpeechEndpoint`, `Backchannel`, `AgentTurnEnd`). Barge-in : Silero écoute pendant que l'agent parle. Déclenchement spéculatif sur `short_silence`, annulé si la parole reprend. `speech_agent: Literal[…,"omni"]` dans `config.py` et la factory.
**Acceptation :** l'orchestrateur et le domaine restent **inchangés**.
**Test :** `test_omni_agent.py` (fakes VAD, LLM et TTS) ; `test_dependency_rule.py` vert.

### UI-14.6 — Console et SDK sans partiels
**Tâches :** `liveClient.ts` et la console tolèrent l'absence de transcript partiel ; `echoCancellation: true` sur `getUserMedia` ; note de compatibilité dans la doc SDK.

### LIVE-14.7 — Rejouer les scénarios complets
**Tâches :** collecte, récap, correction, validation vocale, barge-in, écho, toux, déconnexion, panne du GPU ; en dev, sur les vrais postes.
**Acceptation :** tous les critères de DEC-13.4 sont atteints.

### DEP-14.8 — Bascule de la prod
**Tâches :** `SPEECH_AGENT=omni` en prod ; WhisperLive reste déployable quelques semaines ; mise à jour du runbook et de `DOCUMENTATION_TECHNIQUE.md`.
**Bloqué par :** le contrat d'hébergement validé (Lot 0.3).

---

# EPIC 15 — Correction finale (collecte → correction → récap → final)

**Dépend de :** Lot 0 seulement (marche avec Whisper). **Premier EPIC de la piste B.**

### LIVE-15.1 — Transcript de session en mémoire
**Tâches :** accumulation du transcript complet dans le contexte de session (`application/live/context.py`), effacé à la fin et jamais persisté ; numéro de tour `source_turn` ajouté à `FieldValue` (`domain/value_objects.py`). Ce numéro sert aussi à la réécoute (EPIC 19).
**Test :** le transcript est purgé en fin de session (OBS-10.1).

### LIVE-15.2 — Phase `correction` dans la machine à états
**Tâches :** `orchestrator.py` : nouvel état entre collecte et récap ; l'agent dit une phrase d'attente ; appel au port `FormCorrectorPort` (nouveau, `application/ports/corrector.py`).
**Test :** transitions dans `test_orchestrator` (fake corrector).

### EXTR-15.3 — Adapter de correction
**Tâches :** `infrastructure/extraction/openai_corrector.py` : transcript complet et état du formulaire en entrée, sortie JSON `corrections[] {champ, ancienne, nouvelle, raison}` ; normalisation des dates, doses et unités ; règle : un champ confiant n'est modifié que sur contradiction explicite, appliquée **dans le code**, pas seulement dans la consigne.
**Test :** un champ confiant non contredit n'est jamais modifié.

### LIVE-15.4 — Récap annoté
**Tâches :** `recap.py` annonce chaque correction (« J'ai corrigé la dose… »). Le résultat final porte `corrections[]`.
**Test :** `test_recap` étendu.

---

# EPIC 16 — Intégration par webhook signé

**Dépend de :** 15 (pour `corrections[]` dans `session.completed`). Le reste peut démarrer en parallèle.

### DATA-16.1 — Domaine et migration
**Tâches :** entités `WebhookEndpoint` (url HTTPS, événements, mode léger ou complet, secret chiffré, secret précédent pendant la rotation) et `WebhookDelivery` (event_id, statut, tentatives, sans donnée clinique) ; repositories ; migration Alembic ; clé de chiffrement `WEBHOOK_ENC_KEY` (Fernet) dans l'environnement.
**Test :** le secret est chiffré en base, puis déchiffré correctement.

### INT-16.2 — Signature et envoi
**Tâches :** port `webhook_sender` ; `infrastructure/webhooks/sender.py` (httpx ; en-têtes `X-VTF-Timestamp` et `X-VTF-Signature: v1=HMAC-SHA256(secret, ts + "." + corps brut)`).
**Test :** vecteurs de signature connus ; deux signatures pendant la rotation.

### INT-16.3 — File et réessais dans Redis
**Tâches :** worker `infrastructure/webhooks/worker.py` ; délais 1 min, 5 min, 30 min, 2 h, 12 h, puis abandon ; pour `form.updated`, **seul le dernier état** de la session est gardé (écrasement par clé de session).
**Test :** suite de réessais avec horloge simulée ; regroupement de `form.updated`.

### INT-16.4 — Événements
**Tâches :** `form.updated` (après extraction, seulement si un champ change, `seq` croissant, mode complet seulement), `session.completed`, `session.incomplete`, `webhook.test`. Émission depuis l'orchestrateur par le port.
**Test :** en mode léger, aucune valeur clinique dans le corps envoyé.

### UI-16.5 — Écran d'admin
**Tâches :** URL, événements, mode, secret affiché une seule fois et régénérable, bouton de test, journal des livraisons.

### SDK-16.6 — `verify_signature()`
**Tâches :** SDK Python et TypeScript (temps constant, fenêtre de 5 min) ; exemple de récepteur ; doc ; vérifier `RESULT_RETENTION_SECONDS` par rapport aux réessais.

---

# EPIC 17 — Questions de l'agent et épellation

**Dépend de :** 15. Le seuil VAD de l'épellation (1,5 s) n'est disponible qu'avec l'EPIC 14 ; sur Whisper, on règle le seuil de fin de parole équivalent.

### LIVE-17.1 — File de questions aux pauses
**Tâches :** file dans l'orchestrateur, vidée à la pause suivante ; une question à la fois ; « plus tard » remet la question en fin de dictée, avant la correction ; limite par session (réglage).
**Test :** aucune question n'est posée pendant que l'utilisateur parle ; report par « plus tard ».

### LIVE-17.2 — Assemblage déterministe des lettres
**Tâches :** `application/live/spelling.py` : « deux L », « e accent aigu », « tiret », « comme Anatole » → lettres. Aucun appel LLM.
**Test :** `test_spelling.py`, table de cas exhaustive.

### LIVE-17.3 — Sous-état `epellation`
**Tâches :** déclencheurs (champ `INCERTAIN` de type nom, médicament ou diagnostic ; mot hors lexique sans voisin phonétique ; « je vais épeler ») ; consigne de transcription « lettres seulement » ; relecture lettre par lettre puis mot entier ; 2 essais, puis champ laissé incertain ; limite par session.
**Test :** scénario confirmé, scénario refusé deux fois.

---

# EPIC 18 — Vocabulaire médical et noms ivoiriens

**Dépend de :** 0.4 (corpus). 18.2 nourrit 17.3.

### LEX-18.1 — Lexique structuré par domaine
**Tâches :** étendre `stt/lexicon/` (noms, médicaments DCI et commerciaux, CIM-10, actes, abréviations) avec la source et le type de chaque terme ; `prompt_builder.py` n'injecte que les termes du formulaire en cours (budget de tokens).
**Test :** la consigne reste sous le budget, quelle que soit la taille du lexique.

### LEX-18.2 — Recherche phonétique
**Tâches :** `application/lexicon/phonetic.py` (phonétique française, de type Soundex FR ou Phonex, plus une distance) ; proposition « Vous voulez dire amoxicilline ? » ; repli sur l'épellation si aucun terme n'est assez proche.
**Test :** des paires de mots mal transcrits retrouvent le bon terme.

### LEX-18.3 — Jeu de test séparé
**Tâches :** les phrases de test construites à partir du corpus ne servent jamais à régler la consigne (dossier et règle documentés).

---

# EPIC 19 — Innovations

### INNO-19.1 — Réécouter le passage douteux
**Dépend de :** 15.1 (`source_turn`).
**Tâches :** `application/live/audio_buffer.py` (phrases en mémoire, plafond de taille, purge au `final`) ; messages WS `replay_request {champ}` et `replay_audio` ; bouton dans la console et le SDK.
**Test :** tampon purgé ; plafond respecté ; aucun audio en base ni dans un webhook.

### INNO-19.2 — Lexique propre à chaque médecin
**Dépend de :** 17, 18.
**Tâches :** `practitioner_id` pseudonyme à la création de session ; entité `PractitionerLexicon` et migration ; sources (épellation, corrections, admin) ; validation obligatoire ; **filtre interdisant les champs d'identité du patient** ; page admin ; métrique corrections et épellations par session et par médecin.
**Test :** un nom de patient est refusé à l'entrée dans le lexique.

### INNO-19.3 — Alertes de cohérence (étapes 1 et 2)
**Dépend de :** 15.
**Tâches :** table de référence validée par un médecin (constantes, dates impossibles) ; contradictions internes (allergie et classe thérapeutique, doublon) ; LLM réservé au texte libre ; `alerts[]` dans le résultat, chaque alerte marquée confirmée ou corrigée ; annonce pendant le récap.
**Hors périmètre :** l'étape 3 (doses) attend un avis réglementaire.

---

# EPIC 20 — Fondations live & console de démo

> Objectif : une démo enregistrée où un médecin dialogue avec l'agent en moins d'une seconde de réponse. La console est **la** démo : elle passe par l'API publique, comme un intégrateur.

### LIVE-20.1 — Stabiliser le mode omni
**Tâches :** isoler les tests live du `backend/.env` local (les 3 `test_live_ws` en 4403) ; commiter les logs de latence de `omni.py` et `sandwich.py`.
**Acceptation :** suite verte, que `backend/.env` soit en `sandwich` ou en `omni`.

### LIVE-20.2 — Latence mesurée étape par étape
**Tâches :** horodatages fin de tour → transcription → 1er mot → 1er son, dans les logs et dans un message WS `metrics` optionnel ; rapport p50/p95 dans `bench/scenarios.py`.
**Acceptation :** chaque session de démo produit son budget de latence (cible p50 < 700 ms).

### LIVE-20.3 — Première session réelle contre Qwen3-Omni
**Dépend de :** 20.1, instance GPU actuelle.
**Tâches :** exécuter la recette `docs/live/LIVE-14.7.md` avec un vrai micro ; consigner les résultats et les défauts.

### UI-20.4 — Console de démo
**Tâches :** refonte de `LiveConsolePage` d'après le design lab : conversation par locuteur, formulaire qui se remplit en direct avec bouton ▶ de réécoute, panneau de l'assistante (état écoute/discret), alerte de cohérence, récap ; sélecteur de mode et de voix. Passe par un jeton éphémère de l'API d'intégration, jamais par une route interne.
**Acceptation :** démo jouable de bout en bout sur `consultation_v1`.

### UI-20.5 — Mode démo sans micro
**Tâches :** patient fictif préchargé ; bouton « rejouer un scénario » qui envoie un WAV de `bench/scenarios` dans la session, pour les démos en salle bruyante ou à distance.

### VOX-20.6 — Banc d'écoute des voix
**Tâches :** mêmes 12 répliques générées par chaque moteur candidat (Piper, Chatterbox Multilingual, 2 autres sous licence commerciale vérifiée) ; page d'écoute à l'aveugle avec notes naturel / accent / clarté.
**Acceptation :** 3 médecins ont noté ; un moteur retenu pour l'affinage.

---

# EPIC 21 — Voix d'Abidjan

### VOX-21.1 — Contrat et script d'enregistrement
**Tâches :** contrat type comédien (cession pour entraînement et usage commercial d'une voix de synthèse, rémunération, droit de retrait) relu par un juriste ; script : vocabulaire médical, noms ivoiriens, nombres et posologies, épellation, acquiescements, 3 registres.

### VOX-21.2 — Enregistrement du corpus
**Tâches :** 4 comédiens (2 femmes, 2 hommes), ~15 h chacun, à Abidjan ; contrôle qualité, découpage, transcription alignée ; stockage chiffré **hors git**.

### VOX-21.3 — Synthèse affinée en flux
**Tâches :** affinage du moteur retenu (20.6) ; serveur de synthèse en flux sur GPU ; adapter TTS `abidjan` derrière le port TTS existant ; personas Awa et Kouadio (noms provisoires).
**Acceptation :** 1er son < 150 ms sur le GPU.

### VOX-21.4 — Porte « voix »
**Tâches :** test à l'aveugle, 10 médecins ivoiriens.
**Acceptation :** naturel ≥ 4,2/5 et accent reconnu comme ivoirien par ≥ 80 % des écouteurs. Sinon, la phase est prolongée.

### VOX-21.5 — Jeu de test en vraies voix
**Tâches :** remplacer le jeu de test en voix de synthèse (BENCH-13) par des phrases lues par les comédiens et par des médecins volontaires.

---

# EPIC 22 — Moteur de conversation duplex

### VOX-22.1 — Interruption
**Tâches :** dès que le médecin parle, coupure de la synthèse et vidage de la file audio côté client ; annulation d'écho conservée.
**Acceptation :** l'agent se tait en < 100 ms.

### VOX-22.2 — Fin de tour sémantique
**Tâches :** petit classifieur (texte partiel + durée de pause) qui retarde la fin de tour quand la phrase n'est pas finie (« le patient a… euh… »).
**Test :** 20 phrases inachevées du jeu de test ne déclenchent pas de réponse.

### VOX-22.3 — Acquiescements et amorces
**Tâches :** « mmh », « d'accord », « oui Docteur », « Je note… » pré-générés par persona ; joués pendant une longue dictée ou quand le LLM tarde.

### VOX-22.4 — Mode discret
**Tâches :** détection de deux locuteurs (diarisation légère) → l'agent se tait et confirme à l'écran ; il reprend la parole au récap.
**Fait (2026-12-13) :** le mode discret lui-même (message `discreet`, bouton de la démo, levée automatique au récap).
**Reste :** la détection automatique du second locuteur, qui appellera le même `set_discreet(True, "second_locuteur")`. Elle sera choisie et réglée sur de vrais enregistrements de consultation, par exemple avec un petit modèle d'empreinte vocale. Une heuristique sur la hauteur de voix confondrait deux voix proches.

### VOX-22.5 — Mémoire de session
**Tâches :** l'agent retient et réutilise le nom du patient et les éléments déjà dits (pas de question redondante).

---

# EPIC 23 — Trois modes, PWA, fil de preuve

### PROD-23.1 — Modes ambiant, guidé, dictée
**Tâches :** `mode` dans la création de session ; comportement de l'agent par mode (ambiant = muet jusqu'au récap, guidé = questions, dictée = mise en forme).

### PROD-23.2 — Fil de preuve
**Dépend de :** INNO-19.1.
**Tâches :** chaque champ porte sa phrase source et son horodatage ; réécoute pendant la session à partir du tampon **en mémoire**, purgé au `final` ; le webhook transmet la phrase source, **jamais d'audio** (règle « Données de santé »).

### PROD-23.3 — PWA mobile (mode guidé)
**Tâches :** application installable pour les visites et les centres de santé ; écran d'après le design lab.

### PROD-23.4 — Correction vocale au récap
**Tâches :** « non, 39 de fièvre » corrige le champ visé sans relire tout le récap ; « c'est bon » valide.

---

# EPIC 24 — Plateforme API multi-clients

### API-24.1 — API publique v1
**Tâches :** routes versionnées `/v1` (sessions, formulaires, voix, modes) ; OpenAPI publiée ; compatibilité avec le SDK existant.

### API-24.2 — Isolation par plateforme
**Tâches :** quotas par plateforme ; clés de chiffrement par client ; journal d'audit consultable par la plateforme.

### API-24.3 — Portail développeurs
**Tâches :** clés sandbox et production, sessions récentes, webhooks (livraisons, rejeu), journal d'audit ; parcours « première session en 30 minutes ».

### API-24.4 — Widget intégrable
**Tâches :** web component `<djeli-session>` au-dessus du SDK navigateur (jeton éphémère, voix, mode).
**Acceptation :** intégration dans une page tierce en une ligne.

### API-24.5 — Sortie FHIR
**Tâches :** dossier validé exporté en FHIR (QuestionnaireResponse) en plus du JSON, au choix de la plateforme.

### API-24.6 — Suivi de consommation
**Tâches :** minutes d'audio et sessions par plateforme, visibles dans le portail. Pas de facturation à ce stade.

---

# EPIC 25 — Conformité, hébergement régional, pilotes

### OPS-25.1 — Autorisation ARTCI
**Tâches :** dossier de traitement de données de santé (loi n° 2013-450) déposé en janvier 2027 ; consentement patient affiché et tracé en mode ambiant.

### OPS-25.2 — Hébergement de production
**Remplace :** DEP-14.8.
**Tâches :** GPU en Côte d'Ivoire ou dans la région, ou mode on-premise chez la plateforme. L'instance Novita actuelle (Californie) reste réservée au développement et aux démos en données fictives.

### OPS-25.3 — Pentest externe
**Tâches :** avant l'ouverture publique de l'API.

### OPS-25.4 — Comité médical
**Tâches :** 3 médecins valident la table des alertes et chaque version du lexique.

### OPS-25.5 — Pilotes et lancement
**Tâches :** 2 plateformes intégrées, 3 cliniques pilotes ; mesure de la north star (minutes de saisie économisées par médecin et par semaine).

### OPS-25.6 — Audit de la plateforme (2026-12-18) ✅
**Fait :** dépendances à jour (0 vulnérabilité Python et npm) ; webhooks refusés vers les réseaux internes hors on-premise ; flux audio du WebSocket borné (trame, débit, durée) ; journaux DEBUG sans parole ; images non-root ; documentation alignée. Détail : `docs/SECURITE_REVUE_PRE_PENTEST.md`.
**Reste :** construire et démarrer les images Docker (non testé, Docker arrêté) ; épingler les versions de `chatterbox-server` ; pentest (OPS-25.3). Code v1 de la racine (`app/`, `tests/`, `pyproject.toml`, `requirements.txt`, `pytest.ini`) retiré du dépôt.

---

---

## Ordre de développement conseillé

1. **EPIC 0–1** — socle clean arch + Postgres + clés en DB.
2. **EPIC 6** — briques voix + **stub STT** (débloque le live sans GPU).
3. **EPIC 5** — API d'intégration (jeton éphémère).
4. **EPIC 7–8** — pipeline live sandwich + extraction (le produit prend vie, avec stub).
5. **EPIC 2–4** — sécurité, admin, formulaires dynamiques.
6. **EPIC 9** — frontend Admin (+ console de test live).
7. **EPIC 10–11** — conformité, observabilité, déploiement GPU.
8. **EPICs 12–19 (Qwen3)** — deux pistes parallèles : moteur **12 → 13 → [Go/No-Go] → 14** ; produit **15 → 16 → 17 → 18 → 19** (indépendante de Whisper/Omni).
9. **EPICs 20–25 (plan 2027)** — **20** d'abord (console de démo) ; puis **21 ∥ 22** (la voix) et **24** (plateforme API) en parallèle ; **23** ; **25** en continu jusqu'au lancement.

> Le flux live est testable de bout en bout dès l'EPIC 7 **avec le stub STT** (aucun GPU).
> Bascule prod = `STT_BACKEND=whisperlive` + WhisperLive large-v3 GPU (EPIC 11.1).

---

## Décisions clés (contexte pour Claude Code)

- **Sandwich, pas S2S** : le français impose STT/TTS séparés ; PersonaPlex (S2S) écarté car anglais-only.
- **STT = WhisperLive** (faster-whisper large-v3) : streaming WebSocket, `language=fr`, **hotwords médicaux**, confiance par mot. Tourne CPU en dev, GPU en prod.
- **Deux LLM** : agent (rapide, dialogue) + extracteur (précis, JSON structuré), dérivés d'une seule `FormDefinition`.
- **TTS = Piper** local FR (synthèse par phrase, pas de streaming token-audio).
- **Latence (LIVE-7.4)** : déclenchement **spéculatif** (VAD endpoint + partiel stable), **TTS pipeliné** par phrase, **backchannel**, **barge-in**, prompt caching + warm. Cible **tour ressenti ~1,5–2,5 s** (cf. ARCHITECTURE §5). STT gardé `large-v3` (précision médicale > vitesse).
- **Transport & pattern** inspirés de la doc LangChain voice-agent (pipeline async par événements, mémoire par thread_id).

## Données de santé — règle absolue
Base et portail Admin ne traitent **que des métadonnées** (comptes, clés, formulaires, compteurs).
**Jamais** d'audio ni de transcript clinique persistés. Cf. EPIC 10 (et log level WhisperLive).