# Documentation technique — Voice-to-Form **Live**

> Service B2B de remplissage de **formulaires médicaux par dialogue vocal temps réel**.
> Version backend : **2.0.0** · Agents vocaux : **Omni** (Qwen3-Omni sur GPU, cible actuelle)
> ou **« sandwich »** (STT → LLM → TTS, CPU). Mise à jour : audit du 2026-12-18.
>
> Documents liés : `ARCHITECTURE.md` (détail des couches) · `RUNBOOK.md` (exploitation)
> · `BACKLOG.md` (EPICs) · `sdk/README.md` (intégration cliente) · `README.md` (démarrage).

---

## 1. Vue d'ensemble

Une application cliente intègre notre API ; le médecin parle, un **agent vocal full-duplex**
mène la conversation, et le **formulaire se remplit en direct** par extraction LLM du transcript.
Nous ne fournissons pas d'UI finale — chaque client a la sienne (nous exposons une API + un
portail d'administration).

### Le pipeline « sandwich » (CPU, sans GPU)
Le cœur temps réel décompose la parole en trois maillons remplaçables :

```
  micro client (PCM 24 kHz)                                    voix de l'agent (WAV)
        │                                                              ▲
        ▼                                                              │
  ┌───────────┐   texte    ┌───────────────────┐   phrases   ┌────────────────┐
  │   STT     │──────────► │  Agent (LLM)       │───────────►│   TTS (Piper)  │
  │faster-    │  final     │  Ollama streaming  │  segmentées │  synthèse par  │
  │whisper WS │            └───────────────────┘             │  phrase        │
  └───────────┘                     │ transcript                └────────────────┘
                                     ▼
                          ┌─────────────────────┐
                          │ Extracteur (LLM)    │  → form_state {valeur, confiance}
                          │ Ollama structured   │     poussé au client en direct
                          └─────────────────────┘
```

- **STT** : serveur WebSocket **WhisperLive en ligne de l'équipe** (`ws://srv-team-ia:9300`),
  basé sur faster-whisper (handshake JSON + audio float32, prompt de domaine médical). Le backend
  s'y connecte via l'adaptateur `whisperlive` ; aucun serveur STT local dans la stack.
- **Agent** : réponse conversationnelle courte (1–2 phrases) générée en streaming par **Ollama**.
- **TTS** : `piper-server/` — serveur HTTP encapsulant **Piper** (voix FR `fr_FR-siwis-medium`).
- **Extracteur** : lit le transcript et remplit le formulaire via **Ollama** en sorties structurées
  (JSON schema), en fusionnant sans écraser les champs déjà « confiants ».

### L'agent Omni (`SPEECH_AGENT=omni`, cible actuelle)
Même découpage, mais le STT en streaming est remplacé par **Silero VAD + Qwen3-Omni** :

```
  micro client (PCM16 16 kHz, flux continu)
        │
        ▼
  Silero VAD (CPU, côté backend) ── phrase complète ──► Qwen3-Omni (llama-server, GPU)
                                                          │ 1) transcription (température 0)
                                                          │ 2) réponse de l'agent (même audio)
                                                          ▼
                                        filtres de transcription ──► extracteur ──► form_state
                                                          │
                                                          ▼
                                             TTS : Piper (piper_http) ou moteur
                                             nommé dans TTS_ENGINES (ex. Chatterbox)
```

Le client streame le micro **sans filtrer le silence ni envoyer `end_turn`** : la VAD découpe
les phrases (`session_config.server_vad=true`). Code : `app/infrastructure/speech/omni.py`
(`OmniSttSession` hérite de la session sandwich : mêmes filtres, même TTS).

**Filtres de transcription** (`sandwich.py: _accueillir`, `omni.py`), appliqués avant
l'extraction. Ils existent parce qu'Omni, modèle de langage, *invente* parfois un texte à
partir du silence ou de la voix de l'agent :

| Filtre | Règle | Effet |
|--------|-------|-------|
| Texte sans lettre | « ... », « [silence] », didascalies entre () ou [] | ignoré, ne compte pas comme un tour |
| Écho de l'agent | ≥ 70 % des mots repris de ce que l'agent disait (fenêtre `ECHO_GUARD_TAIL_S`) | ignoré |
| Reprise partielle | ≥ 40 % des mots repris | gardé, valeurs « incertain » |
| Récitation du lexique | termes de la consigne d'affilée, ou ≥ 75 % du texte fait de ces termes | retranscrit sans lexique, valeurs « incertain » |
| Débit impossible | plus de 4,5 mots par seconde d'audio (+ 2 mots) | rejeté (invention) |

### Stack technique
| Domaine | Technologie |
|---------|-------------|
| Backend | Python 3.11+ (3.13 : `audioop-lts`), FastAPI 0.168 async, SQLAlchemy 2.1, clean architecture |
| Base de données | PostgreSQL (asyncpg) + SQLAlchemy 2.0 async + Alembic |
| Cache / éphémère | Redis (jetons, pub/sub, rate-limit) |
| Frontend admin | React 19 + React Router 7 + TypeScript 7 (Vite 8) → nginx 1.28 |
| Agent Omni | Qwen3-Omni (llama-server, llama.cpp CUDA) sur GPU, Silero VAD (ONNX, CPU) |
| STT | faster-whisper (CPU) via WebSocket type WhisperLive |
| TTS | Piper (CPU) via serveur HTTP dédié |
| Agent + extraction | Ollama Cloud (`https://ollama.com`, clé API) |
| Reverse-proxy / TLS | Caddy |
| Orchestration | Docker Compose (profils dev / voice / prod) |

---

## 2. Architecture logicielle (clean architecture)

Le backend (`backend/app/`) applique la **règle de dépendance** : les couches internes ignorent
les couches externes. Un test AST garde-fou vérifie que le domaine ne dépend d'aucune infra.

```
interface  ─► application ─► domain            (dépendances pointant vers l'intérieur)
     └────────► infrastructure ─┘              (l'infra implémente les ports de l'application)
```

| Couche | Rôle | Contenu clé |
|--------|------|-------------|
| **domain** | Entités & règles pures (aucune dépendance externe) | dataclasses `Account`, `ApiKey`, `FormDefinition`, `FormField`, `LiveSession`, `FormState`, `FieldValue`, `UsageRecord` ; enums `Language`, `Confidence`, `FieldType`, `FormStatus`, `SessionStatus` ; erreurs métier |
| **application** | Cas d'usage + **ports** (Protocols) | orchestrateur `RunLiveDialogue`, `FormExtractor`, cas d'usage admin/intégration, segmenteur de phrases, builders de schéma/persona ; ports repos, speech, STT, TTS, extraction, tokens, métriques, etc. |
| **infrastructure** | Adapters concrets des ports | STT/TTS/agent/extraction (voir §3.2), SQLAlchemy (models/repos/mappers), sécurité (JWT, argon2, SHA-256), observabilité, rate-limit, result store |
| **interface** | Entrées HTTP/WS + composition root | `main.py` (factory FastAPI), routers REST + WebSocket, middlewares, `deps.py` (injection de dépendances) |

### Injection de dépendances (`interface/deps.py`)
- **Singletons** (LRU) : `speech_agent`, `token_service`, `result_store`, `metrics`, `key_hasher`,
  `replay_guard`, `extractor`, `password_hasher`, `admin_token_service`, `rate_limiter`.
- **Par requête** : `db_session` (AsyncSession) + repos (`account_repo`, `apikey_repo`, `form_repo`,
  `session_repo`, `usage_repo`).
- **Auth** : `require_admin` (jeton admin), `current_account` (clé API → compte).

Tout cas d'usage dépend d'un **port**, jamais d'une implémentation → backends interchangeables et
testables avec des faux (stubs).

---

## 3. Composants de déploiement (Docker)

Chaque serveur est un **composant Docker distinct**, orchestré par `docker-compose.yml`.

| Service | Image / build | Port | Profils | Rôle |
|---------|---------------|------|---------|------|
| `backend` | `./backend/Dockerfile` | 8000 | dev, prod | API FastAPI (REST + WebSocket live) |
| `frontend` | `./frontend/Dockerfile` | 5173→80 | dev, prod | Portail admin React (nginx) |
| `db` | `postgres:16-alpine` | interne | dev, prod | Métadonnées (comptes, clés, formulaires, usage) |
| `redis` | `redis:7-alpine` | interne | dev, prod | Jetons / pub-sub / rate-limit |
| `migrate` | `./backend` (one-shot) | — | dev, prod | `alembic upgrade head` (bloquant avant backend) |
| `piper` | `./piper-server/Dockerfile` | 5000 | voice, prod | TTS Piper (HTTP) |
| `proxy` | `caddy:2-alpine` | 80/443 | prod | Reverse-proxy + TLS automatique |

> Agent + extraction LLM = **Ollama Cloud** (`OLLAMA_HOST=https://ollama.com` + `OLLAMA_API_KEY`) : pas de service `ollama` dans la stack.

### 3.1 Profils Compose
- **`dev`** — pile minimale hors-ligne (`backend`+`db`+`redis`+`frontend`+`migrate`) avec
  `SPEECH_AGENT=stub`. Aucun modèle, aucun GPU. `docker compose --profile dev up --build`.
- **`voice`** — ajoute le TTS local `piper`. Se combine avec `dev`
  pour tester en local : `docker compose --profile dev --profile voice up`. Le STT (serveur en
  ligne `ws://srv-team-ia:9300`) et le LLM (Ollama Cloud) sont des services externes, pas locaux.
- **`prod`** — pile complète + `proxy` TLS. `docker compose --profile prod up --build -d`.

> La bascule stub ↔ sandwich se fait par **`SPEECH_AGENT` dans `.env`**, pas par un profil.
> Le backend appelle `piper`, le STT en ligne et Ollama Cloud **paresseusement** (au fil du
> dialogue) : le profil `dev` reste donc autonome sans ces services.

### 3.2 Backends interchangeables (pilotés par `.env`)
| Maillon | Var | Valeurs |
|---------|-----|---------|
| Agent vocal | `SPEECH_AGENT` | `stub` (dev) · `omni` (Qwen3-Omni, GPU) · `sandwich` (CPU) · `llm` (texte seul) |
| STT | `STT_BACKEND` | `stub` · `whisperlive` (→ serveur en ligne `ws://srv-team-ia:9300`) |
| TTS | `TTS_BACKEND` | `stub` · `piper_http` (→ `piper:5000`, recommandé) · `piper` (binaire local) |
| Moteurs TTS nommés | `TTS_ENGINES` | `{"chatterbox": "http://…:5100"}` : une voix `chatterbox:femme40` part vers ce serveur (même contrat que `piper-server`) ; toute autre voix reste sur Piper |
| Agent LLM | `AGENT_BACKEND` | `scripted` (dev) · `ollama` (streaming) · `openai_compat` (llama-server, GPU) |
| Extraction | `EXTRACTOR_BACKEND` | `null` (dev) · `keyword` · `ollama` · `openai_compat` (JSON imposé) |

**Le LLM auto-hébergé** (EPIC 12) : `llama-server` (llama.cpp CUDA) sert Qwen3-Omni sur un GPU
Novita L40S, avec une API compatible OpenAI. Le backend l'atteint par `LLM_URL` à travers un tunnel
SSH (dev) ou WireGuard (prod), et s'authentifie avec `LLM_API_KEY`. Le serveur n'est **jamais** public.
Un client HTTP unique (`app/infrastructure/llm/openai_compat.py`) sert l'agent
(`OpenAICompatStreamingReply`, flux SSE) et l'extracteur (`OpenAICompatFlatExtractor`, JSON imposé
par `response_format`). Si le GPU ne répond plus (délai, connexion, 5xx, clé refusée), le client lève
`LlmUnavailableError`. Le sandwich émet alors `SpeechError(code="llm_unavailable")`, et
l'orchestrateur réagit dans cet ordre :

1. il envoie `{"type":"error","code":"llm_unavailable"}` au client ;
2. il fait prononcer un message de secours par Piper ;
3. il clôt la session en `incomplet`, en conservant les champs déjà extraits ;
4. il incrémente la métrique `llm_unavailable_total`.

Mise en place et vérification : `infra/gpu/README.md`, puis `python -m app.infrastructure.llm.check`.

**Le serveur STT** (WhisperLive en ligne de l'équipe, `ws://srv-team-ia:9300`) : à la connexion le
client envoie une config JSON, le serveur répond `SERVER_READY`, puis reçoit de l'audio
**float32 16 kHz**, applique un VAD par énergie (RMS) + silence, transcrit par lots, filtre les
hallucinations de sous-titres, et émet des segments `{text, completed, words}`. Côté backend,
l'adaptateur `whisperlive` (`app/infrastructure/stt/whisperlive.py`) parle ce protocole.

**Le serveur Piper** (`piper-server/server.py`, piper-tts 1.9.2) : `POST /synthesize {text, voice}`
→ `audio/wav`, `POST /stream` → PCM16 par phrase, toujours à 22 050 Hz (`X-Sample-Rate`). Voix
« humanisée » par défaut : `PIPER_LENGTH_SCALE=1.08`, `PIPER_NOISE_SCALE=0.75`,
`PIPER_NOISE_W=0.9`, pause de 180 ms entre phrases (`PIPER_SENTENCE_PAUSE_MS`) ; une voix
multi-locuteur se désigne `chemin.onnx#locuteur`. La voix `.onnx` (~63 Mo) est fournie par
**volume** (`./voices:/voices:ro`) et non baked dans l'image. Adapter côté backend :
`app/infrastructure/tts/piper_http.py` (`PiperHttpTts`).

**Le serveur Chatterbox** (`chatterbox-server/`, GPU, optionnel) : voix clonée `femme40`, même
contrat HTTP que Piper. Plus naturelle, mais 3,7 à 5,9 s de latence au premier son mesurées en
test (2026-12-17) : non retenue pour le temps réel, voix par défaut = Piper.

---

## 4. Flux fonctionnels

### 4.1 Intégration server-to-server + jeton éphémère
La **clé API reste sur le backend client** ; son frontend ouvre le WebSocket avec un **jeton JWT
court** (défaut 60 s), jamais la clé API dans le navigateur.

```
Backend client ──(X-API-Key)──► POST /v1/integration/sessions
                                      │  crée LiveSession + mint jeton éphémère (aud=session, jti)
                                      ▼
        { session_id, ws_url, token, language, form_schema, expires_at }
                                      │
Frontend client ──(ws_url?token=…)──► WS /v1/live/{session_id}
                                      │  vérifie signature+exp+aud+anti-rejeu(jti)+Origin
                                      │  dialogue full-duplex (audio ↔, transcript, form_state)
                                      ▼
Backend client ──(X-API-Key)──► GET /v1/integration/sessions/{id}/result → { statut, formulaire }
```

### 4.2 Boucle de dialogue live (`RunLiveDialogue`)
Deux boucles concurrentes relayées par l'orchestrateur :
- **client → agent** : trames audio + messages de contrôle (`end_turn`, `user_text`).
- **agent → client** : audio de l'agent, transcrits (`user`/`agent`), `form_state`,
  `awaiting_confirmation`, `final`.

À chaque transcript utilisateur, l'**extracteur** met à jour le `FormState` (fusion sans écraser
un champ confiant) et le nouvel état est poussé au client. La **complétion** (tous les champs
requis « confiants ») ne clôt PAS la session : elle fait passer en **phase récapitulatif** —
l'agent relit les valeurs (récap déterministe, lu par le TTS) et attend la **validation vocale**
de l'utilisateur (« oui c'est bon » → `final`/`termine`). Les corrections en phase récap peuvent
écraser un champ confiant (`allow_overwrite`). L'état du formulaire est aussi poussé au LLM agent
à chaque tour (message système glissant) pour un dialogue naturel qui ne redemande pas le déjà
noté. Garde-fous de longueur, **toujours annoncés à voix haute avant de clore** :
- collecte : `max(MAX_USER_TURNS, TURNS_PER_FIELD × nombre de champs)` tours → `incomplet` ;
- récapitulatif : le plafond global ne s'applique pas ; `MAX_RECAP_TURNS` réponses
  consécutives sans validation ni correction → `non_valide` (une correction remet le compteur
  à zéro) ;
- un texte vide ou sans lettre ne compte pas comme un tour.

`stop`/déconnexion en récap sauvegarde aussi en `non_valide`. Leviers de latence :
déclenchement spéculatif, barge-in, backchannel, TTS par phrase, cache de prompt
(cf. `ARCHITECTURE.md §5`).

**Correction finale (EPIC 15)** : avec `CORRECTOR_BACKEND=openai_compat`, la machine à états
devient collecte → **correction** → récap → final. La dictée de la session est gardée en mémoire
(`SessionTranscript`, répliques numérotées par tour). Elle est vidée à la clôture et n'est jamais
stockée. À la complétion :

1. l'agent dit une phrase d'attente ;
2. le correcteur relit toute la dictée et **propose** des corrections (contradiction, format,
   lexique) ;
3. `application/live/correction.py` **décide** : un champ confiant n'est modifié que si la dictée
   le justifie (valeur énoncée, mêmes nombres pour un format, simple orthographe pour le lexique) ;
4. le récap annonce chaque correction retenue (« J'ai corrigé la dose : 500 mg au lieu de 50 mg. ») ;
5. `awaiting_confirmation`, `final` et le résultat stocké portent `corrections[]`.

Chaque valeur garde le tour qui l'a produite (`FieldValue.source_turn`).

---

## 5. API

Base d'URL en prod : `https://$DOMAIN`. Swagger : `/docs`.

### 5.1 Intégration cliente — `/v1/integration` (auth `X-API-Key`)
| Méthode | Chemin | Rôle |
|---------|--------|------|
| GET | `/forms` | Liste des formulaires **publiés** du compte |
| GET | `/forms/{form_id}` | Schéma d'un formulaire publié |
| POST | `/sessions` | Crée une session live + jeton éphémère |
| GET | `/sessions/{session_id}/result` | Récupère le formulaire final |

### 5.2 WebSocket live — `/v1/live/{session_id}?token=…`
Messages entrants : trames binaires audio, `{"type":"end_turn"}`, `{"type":"user_text","text":…}`.
Messages sortants : `{"type":"transcript",…}`, `{"type":"form_state","state":{champ:{valeur,confiance}}}`,
`{"type":"awaiting_confirmation","recap":…}` (formulaire complet, validation vocale attendue),
`{"type":"final",…}`, audio binaire de l'agent.
Codes de fermeture : `4401` jeton invalide/expiré/rejoué · `4403` origine refusée · `4404` session/compte/formulaire introuvable
· `1009` trame audio trop grosse (`WS_MAX_FRAME_BYTES`) · `1008` audio envoyé plus vite que
`WS_AUDIO_RATE_FACTOR` × temps réel, ou session ouverte au-delà de `LIVE_SESSION_MAX_SECONDS`.
Dans ces deux derniers cas, le formulaire est enregistré en `incomplet`.

### 5.2 bis API publique de la plateforme — `/v1/*` (auth `X-API-Key`)
Découverte : `GET /v1/voices`, `/v1/modes`, `/v1/hosting`, `/v1/consent`,
`/v1/fhir/structure-definitions`. Portail développeurs : `GET /v1/portal/overview`,
`GET|POST /v1/portal/keys`, `DELETE /v1/portal/keys/{key_id}`, `GET /v1/usage`, `GET /v1/sessions`,
`GET /v1/audit`. Webhooks : `GET /v1/webhook`, `GET /v1/webhook/deliveries`,
`POST /v1/webhook/test`, `POST /v1/webhook/deliveries/{event_id}/replay`.

### 5.3 Admin — `/admin/api` (auth JWT admin `require_admin`)
| Domaine | Endpoints |
|---------|-----------|
| Auth | `POST /login`, `POST /refresh`, `GET /me` |
| Comptes | `POST/GET /accounts`, `GET/PATCH /accounts/{id}` (langue, persona, voix, origines, actif) |
| Clés API | `POST/GET /accounts/{id}/keys`, `DELETE /accounts/{id}/keys/{key_id}` (clé en clair affichée 1×) |
| Formulaires | `POST/GET /accounts/{id}/forms`, `GET/PATCH …/{form_id}`, `POST …/{form_id}/publish` (versionnage draft→published) |
| Usage, audit | `GET /accounts/{id}/usage`, `GET /accounts/{id}/audit` |
| Webhooks | `GET/PUT/DELETE /accounts/{id}/webhook`, `POST …/webhook/secret`, `DELETE …/webhook/secret/previous`, `POST …/webhook/test`, `GET …/webhook/deliveries` |
| Lexique des médecins | `GET /practitioner-domains`, `GET/POST /accounts/{id}/practitioner-terms`, `POST …/{term_id}/validate` · `…/reject`, `GET /accounts/{id}/practitioners/stats` |
| Comité médical | `GET /committee`, `POST/PATCH /committee/members…`, `GET /committee/referentiels/{ref}`, `POST …/decisions` |

### 5.4 Ops
| Méthode | Chemin | Rôle |
|---------|--------|------|
| GET | `/health` | `{"status":"ok"}` (exempté du rate-limit) |
| GET | `/metrics` | Snapshot d'observabilité (agrégats, **sans PHI**) — **jeton Admin requis** |

### 5.5 Codes d'erreur
| Code | Sens |
|------|------|
| 401 `non_autorise` | clé API / jeton invalide |
| 404 `non_trouve` | formulaire / session inconnu |
| 422 `validation` | requête invalide |
| 429 `quota_depasse` | limite de débit |
| 503 `service_indisponible` | modèle / LLM injoignable |

---

## 6. Modèle de données

### 6.1 Entités du domaine (dataclasses pures)
- **FormField** : `name`, `label`, `type` (`FieldType`), `required`, `enum_values`, `description`.
- **FormDefinition** : `account_id`, `form_id` (slug), `titre`, `fields`, `langue?`, `version`,
  `statut` (draft/published). Propriété `required_fields`. Modèle **plat** (pas de groupes imbriqués).
- **Account** : `nom`, `email_contact` (unique), `langue`, `persona_prompt`, `voice_prompt`,
  `actif`, `allowed_origins` (CORS par compte).
- **ApiKey** : `account_id`, `key_prefix` (affichage), `key_hash` (SHA-256, **jamais en clair**),
  `label`, `actif`.
- **LiveSession** : `account_id`, `form_id`, `id` (UUID), `statut`, `expires_at`.
- **UsageRecord** : `account_id`, `endpoint`, `horodatage` (**métadonnée de facturation, pas de PHI**).
- **FieldValue** / **FormState** : résultat d'extraction `{valeur, confiance}` par champ (clés FR).

`FieldType` : `STRING`, `TEXT`, `DATE`, `INT`, `NUMBER`, `ENUM`, `BOOL`.
`Confidence` : `CONFIANT`, `INCERTAIN`, `MANQUANT`.

### 6.2 Tables (SQLAlchemy) & migrations
Tables : `accounts`, `api_keys`, `form_definitions`, `live_sessions`, `usage_records`,
`audit_events`, `webhook_endpoints`, `webhook_deliveries`, `practitioner_terms`,
`committee_members`, `committee_decisions`.
- `api_keys.key_hash` unique ; `form_definitions` unique `(account_id, form_id, version)`.
- **Aucune colonne clinique** (test d'audit garde-fou).

Migrations Alembic (`backend/migrations/versions`), dans l'ordre :

| Révision | Contenu |
|----------|---------|
| `41c43edd76dc` | schéma initial (5 tables, index, contraintes) |
| `70002aa1f713` | `accounts.allowed_origins` |
| `a3f9c2d41b07` | webhooks : points de livraison (secret chiffré) et journal (EPIC 16) |
| `b8e41d7c9a20` | lexique propre à chaque médecin, pseudonyme, compteurs (INNO-19.2) |
| `c5d2a9e7f314` | mode de l'agent par session : guide, ambiant, dictée (PROD-23.1) |
| `d7a3e1b5c829` | voix choisie par la plateforme pour la session (API-24.1) |
| `e4b8c2f6a173` | quotas par plateforme et journal d'audit (API-24.2) |
| `f1c9d3a7b265` | clés et sessions sandbox (API-24.3) |
| `a2d6e8f4c917` | consommation des sessions : ouverture, fin, secondes d'audio (API-24.6) |
| `b7f3c1d9e482` | consentement du patient en mode ambiant (OPS-25.1) |
| `c3e8a5b2d716` | comité médical : médecins et avis sur les référentiels (OPS-25.4) — **head** |

`alembic check` : aucun écart entre modèles et migrations (vérifié le 2026-12-18).

---

## 7. Configuration (variables d'environnement)

Source : `backend/app/infrastructure/config.py` (`Settings`, pydantic-settings, 12-factor).
Copier `.env.example` → `.env`. Voir aussi `backend/.env.example`.

| Variable | Défaut | Rôle |
|----------|--------|------|
| `DATABASE_URL` | `postgresql+asyncpg://vtf:vtf@db:5432/voicetoform` | Base Postgres (asyncpg) |
| `REDIS_URL` | `redis://redis:6379/0` | Redis |
| `SPEECH_AGENT` | `stub` | Agent vocal (voir §3.2) |
| `STT_BACKEND` | `stub` | Backend STT |
| `WHISPERLIVE_URL` | `ws://srv-team-ia:9300` | Serveur STT WhisperLive en ligne de l'équipe |
| `WHISPER_MODEL` | `small` | Modèle Whisper (`large-v3` si CPU costaud) |
| `STT_LANGUAGE` | `""` | Vide ⇒ langue du compte/formulaire |
| `STT_LEXICON_ENABLED` | `true` | Lexique global de hotwords (noms ivoiriens/africains + médical) |
| `STT_LEXICON_DIR` | `""` | Vide ⇒ lexique embarqué (`app/infrastructure/stt/lexicon/`) |
| `STT_HOTWORDS_MAX_WORDS` | `100` | Cap des hotwords envoyés (fenêtre de prompt Whisper ~224 tokens) |
| `STT_INITIAL_PROMPT` | `""` | Prompt de domaine transmis au STT (optionnel) |
| `AUDIO_INPUT_RATE` | `16000` | Taux de l'audio envoyé par le client (la console et le SDK rééchantillonnent en 16 kHz ; un autre taux est converti en 16 kHz côté STT) |
| `TTS_BACKEND` | `stub` | `piper_http` (Docker) / `piper` (local) |
| `PIPER_URL` | `http://piper:5000` | Serveur Piper HTTP (backend `piper_http`) |
| `PIPER_VOICE` / `TTS_VOICE_PATH` | — | Chemin voix `.onnx` |
| `PIPER_BINARY` | `piper` | Exécutable Piper (backend `piper` local) |
| `AGENT_BACKEND` | `scripted` | `ollama` en prod |
| `EXTRACTOR_BACKEND` | `null` | `ollama` en prod |
| `OLLAMA_HOST` | `https://ollama.com` | Ollama Cloud (nécessite `OLLAMA_API_KEY`) |
| `OLLAMA_MODEL` | `gpt-oss:120b-cloud` | Modèle agent/extracteur par défaut |
| `LLM_AGENT_MODEL` / `LLM_EXTRACTOR_MODEL` | `""` | Modèles distincts (vide ⇒ `OLLAMA_MODEL`) |
| `JWT_SECRET` | **(obligatoire, ≥32)** | Signature des jetons |
| `ADMIN_EMAIL` | `admin@local` | Compte admin |
| `ADMIN_PASSWORD` / `ADMIN_PASSWORD_HASH` | — | Clair (dev) / argon2 (prod, prioritaire) |
| `ADMIN_ACCESS_TTL_MINUTES` / `ADMIN_REFRESH_TTL_DAYS` | `30` / `7` | Durées jetons admin |
| `RATE_LIMIT_PER_MINUTE` | `120` | Rate-limit par IP |
| `SPECULATIVE_TRIGGER` | `false` | Déclenchement spéculatif (VAD) |
| `BARGE_IN` | `true` | Interruption de l'agent |
| `BACKCHANNEL` / `BACKCHANNEL_TEXT` | `false` / `D'accord…` | Accusé immédiat |
| `AGENT_MAX_TOKENS` | `1024` | Budget de génération de l'agent |
| `TTS_SENTENCE_CHUNKING` | `true` | Synthèse par phrase |
| `PROMPT_CACHE` | `true` | Cache du préfixe de prompt |
| `DEFAULT_LANGUAGE` | `fr` | Langue par défaut |
| `CORS_ORIGINS` | `[]` | Origines autorisées (JSON) |
| `SESSION_TOKEN_TTL_SECONDS` | `60` | Durée du jeton éphémère |
| `RESULT_RETENTION_SECONDS` | `600` | Rétention du formulaire final (PHI) |
| `MAX_USER_TURNS` | `20` | Plancher du plafond de tours en collecte |
| `TURNS_PER_FIELD` | `3` | Plafond relevé à `TURNS_PER_FIELD × nombre de champs` pour les longs formulaires |
| `MAX_RECAP_TURNS` | `6` | Réponses sans validation ni correction au récap avant clôture `non_valide` |
| `ECHO_GUARD_TAIL_S` | `1.5` | Fenêtre après la fin de parole de l'agent où un texte capté est comparé à ses mots (0 = garde désactivée) |
| `TTS_ENGINES` | `{}` | Moteurs TTS nommés (JSON), ex. `{"chatterbox": "http://127.0.0.1:5100"}` |
| `VOICES` / `DEFAULT_VOICE` | `awa` | Catalogue des voix exposées (`/v1/voices`) et voix par défaut |
| `LOG_TRANSCRIPTS` | `false` | Dev : écrit chaque réplique dans les journaux. **Refusé avec `REAL_PATIENT_DATA=true`** |
| `REAL_PATIENT_DATA` | `false` | Instance en données réelles : impose une région d'hébergement autorisée, refuse le stub et `LOG_TRANSCRIPTS` |
| `WS_MAX_FRAME_BYTES` | `256000` | Trame audio maximale (≈ 8 s à 16 kHz) ; au-delà, fermeture `1009` (0 = sans limite) |
| `WS_AUDIO_RATE_FACTOR` | `2.0` | Débit audio toléré en multiple du temps réel (+ 10 s d'avance) ; au-delà, `1008` (0 = sans limite) |
| `LIVE_SESSION_MAX_SECONDS` | `3600` | Durée maximale d'une session live ; au-delà, `1008` (0 = sans limite) |
| `WEBHOOK_ALLOW_PRIVATE_NETWORKS` | `false` | Webhooks vers des adresses non publiques (10/8, 192.168/16, Tailscale…) : **on-premise uniquement** |
| `LOG_LEVEL` | `INFO` | Niveau des journaux. Même en `DEBUG`, aucun texte dicté ni réplique n'est écrit |

---

## 8. Sécurité

- **Deux JWT distincts** : jeton **admin** (access/refresh, `require_admin`) ≠ jeton **éphémère**
  de session live (`aud`=session, `jti` anti-rejeu, TTL court). `JWT_SECRET` ≥ 32 (validator).
- **Clés API** : hachées **SHA-256 en base** (jamais en clair) ; affichées une seule fois à la
  création. Rotation/révocation scopées par compte.
- **Mots de passe admin** : hachés **argon2** ; `ADMIN_PASSWORD_HASH` prioritaire en prod.
- **CORS par compte** (`Account.allowed_origins`) + global `CORS_ORIGINS`. WS : contrôle d'`Origin`
  (fermeture `4403`).
- **Rate-limiting** par IP + **en-têtes de sécurité** (CSP, HSTS, nosniff, Referrer-Policy) via
  middlewares. `/health` exempté.
- **Anti-rejeu** du jeton live via `jti` (usage unique). ⚠️ Le garde de rejeu et le result store
  sont **en mémoire** : un déploiement multi-worker nécessite un backend Redis partagé.
- **Webhooks** : HTTPS obligatoire, redirections non suivies, signature HMAC ; boucle locale,
  lien local (métadonnées cloud) et multicast toujours refusés ; adresses non publiques refusées
  sauf `WEBHOOK_ALLOW_PRIVATE_NETWORKS=true` (on-premise).
- **Flux audio borné** : taille de trame, débit (× temps réel) et durée de session plafonnés
  (§5.2) : un client ne peut pas faire tourner le GPU sans limite.
- **Images Docker non-root** (backend, Piper, STT : utilisateur `djeli`, uid 10001) ; Piper
  épinglé ; frontend construit avec `npm ci`.
- Revue détaillée et risques acceptés : `docs/SECURITE_REVUE_PRE_PENTEST.md`.

---

## 9. Données de santé — conformité

- **Aucune persistance** d'audio ni de transcript. La base ne stocke que des **métadonnées**
  (comptes, clés, formulaires, usage).
- Le **formulaire final** est gardé en mémoire à TTL court (`RESULT_RETENTION_SECONDS`) puis purgé.
- **Piper (TTS) auto-hébergé.** ⚠️ **Ollama Cloud** (agent + extraction) est un **service tiers** :
  le transcript envoyé pour l'extraction transite par `ollama.com`. À arbitrer pour les données de
  santé (revenir à un Ollama auto-hébergé si aucun envoi tiers n'est acceptable).
- **Logs JSON sans contenu clinique**, y compris en `LOG_LEVEL=DEBUG` (longueurs seulement) ;
  le seul journal du texte dicté est `LOG_TRANSCRIPTS=true`, refusé en données réelles.
  `/metrics` = agrégats uniquement (test d'audit garde-fou).
- **GPU Novita (Californie)** : données fictives uniquement ; `REAL_PATIENT_DATA=true` y est
  refusé par la région de traitement.

---

## 10. Observabilité

- `GET /metrics` : `InMemoryMetrics` — compteurs (`ws_connections`, `sessions_completed/incomplete`,
  `user_turns`) et latences (`form_state_latency_ms`). Aucun PHI.
- Logs structurés JSON initialisés au démarrage (`lifespan`).
- Usage facturable : un `UsageRecord` est écrit à la création de session
  (`GET /admin/api/accounts/{id}/usage`).

---

## 11. Tests

- Suite backend : `cd backend && .venv/Scripts/python.exe -m pytest` (mocks STT/TTS/LLM ;
  les tests `integration` nécessitant des services réels sont **skippés par défaut**).
- Couverture : clean-archi (garde-fou AST), sécurité/jetons, admin CRUD, form builder,
  orchestrateur live, extraction, segmenteur, adapters STT/TTS.
- Front : `cd frontend && npm run build` (tsc + vite).
- État au 2026-12-18 : **699 tests** backend verts, `ruff check` propre (règles E4/E7/E9/F
  figées dans `pyproject.toml`), `pip-audit` et `npm audit` sans vulnérabilité.
- Contrôles de dépendances : `.venv\Scripts\python.exe -m pip_audit` · `npm audit --omit=dev` ;
  après une mise à jour, régénérer le lock (`scripts\lock_deps.py`).

---

## 12. Arborescence du dépôt

```
voice-to-form/
├─ backend/                 # API FastAPI (clean architecture)
│  ├─ app/{domain,application,infrastructure,interface}
│  ├─ migrations/           # Alembic (11 révisions)
│  ├─ scripts/              # hash_password.py, seed_dev.py, lock_deps.py
│  ├─ tests/                # pytest
│  └─ Dockerfile
├─ frontend/                # Admin React + TS (Vite) → nginx  (Dockerfile)
├─ piper-server/            # TTS Piper (HTTP)                 (Dockerfile)
├─ chatterbox-server/       # TTS voix clonée (GPU, optionnel, même contrat que Piper)
├─ stt-server/              # STT faster-whisper (WebSocket)  (Dockerfile)
├─ sdk/                     # SDK Python + TypeScript + doc intégration
├─ deploy/onprem/           # déploiement en établissement (compose + .env.example)
├─ infra/Caddyfile          # reverse-proxy TLS (prod)
├─ infra/gpu/               # llama-server Qwen3-Omni (GPU) + tunnel
├─ docs/                    # revue sécurité, études, archives
├─ voices/                  # voix Piper .onnx (montée en volume)
├─ docker-compose.yml       # profils dev / voice / prod
├─ .env.example             # configuration (copier en .env)
├─ scripts/deploy_voice.sh  # copie des voix .onnx vers le serveur
└─ ARCHITECTURE.md · RUNBOOK.md · BACKLOG.md · README.md · DEV_LOCAL.md · DOCUMENTATION_TECHNIQUE.md
```

> L'ancien pipeline v1 (turn-based Whisper→LLM→Piper, dossiers racine `app/` et `tests/`) a
> été retiré du dépôt le 2026-12-18 ; il reste dans l'historique git (commit `35ae562` et
> antérieurs). Son backlog est archivé : `docs/BACKLOG_v1_voice_to_form_archive.md`.
