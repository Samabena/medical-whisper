# SDK & Intégration — Voice-to-Form Live

> **Pour intégrer Djeli, commencez par le guide : page `/docs` de votre instance** (source :
> `frontend/src/docs/integration.md`). Ce fichier détaille les SDK et certains points avancés.

> Objectif : intégrer le remplissage vocal en **moins de 30 minutes**, sans jamais
> exposer votre clé API au navigateur.

## Le modèle d'intégration (server-to-server + jeton éphémère)

```
1. VOTRE BACKEND ──POST /v1/integration/sessions (X-API-Key)──► Voice-to-Form
                 ◄── { session_id, ws_url, token, language, form_schema }

2. VOTRE FRONTEND ──wss ws_url ?token=…──► Voice-to-Form   (micro ↔ voix, temps réel)
                 ◄── form_state (champs remplis en direct), audio de l'agent

3. VOTRE BACKEND ──GET /v1/integration/sessions/{id}/result (X-API-Key)──► formulaire final
```

- La **clé API** reste sur votre backend (étapes 1 et 3).
- Le **jeton** (court, ~60 s) autorise une seule session WebSocket côté frontend (étape 2).

---

## Étape 1 — Démarrer une session (votre backend)

### Python
```python
from voice_to_form_client import VoiceToFormClient

vtf = VoiceToFormClient("https://api.voice-to-form.example", api_key="VOTRE_CLE")
session = vtf.create_session(form_id="consultation")
# → renvoyez session["ws_url"], session["token"], session["form_schema"] à votre frontend
```

### TypeScript / Node
```ts
import { VoiceToForm } from "./server";

const vtf = new VoiceToForm("https://api.voice-to-form.example", "VOTRE_CLE");
const session = await vtf.createSession("consultation");
```

## Étape 2 — Dialogue vocal (votre frontend)
```ts
import { createAgentPlayer, startLiveSession } from "./browser";

const player = createAgentPlayer();                // depuis un clic, sinon le son est bloqué
const live = await startLiveSession(session.ws_url, session.token);
live.onFormState((state) => renderForm(state));    // champs remplis en direct
live.onAgentAudio(player.play);                    // voix de l'agent
live.onInterrupted(player.flush);                  // le médecin a repris la parole
live.onAwaitingConfirmation((recap, alerts) => showRecap(recap, alerts));
live.onFinal((form, { statut }) => finish(statut, form)); // seul « termine » est validé à la voix
live.onError((message) => showError(message));
live.onClose(() => player.close());
// live.stop() pour terminer
```

### Compatibilité : détection de parole côté serveur (agent Omni)

Le premier message reçu sur le WebSocket annonce le mode d'écoute :

```json
{ "type": "session_config", "server_vad": true }
```

| `server_vad` | Agent | Ce que doit faire votre client |
|---|---|---|
| `true` | Omni (Silero côté serveur) | Streamer le micro **en continu, silences compris**. Ne pas filtrer le silence, ne pas envoyer `end_turn` sur un minuteur : le serveur détecte les pauses, y compris les pauses longues d'une épellation (1,5 s). |
| `false` | sandwich / WhisperLive | Comportement historique : un VAD client et un `end_turn` après un silence restent possibles. |

- **Pas de transcript partiel** en mode `server_vad` : le texte de l'utilisateur arrive en
  `transcript` final, une fois la phrase terminée (`live.onTranscript(cb)`, 3ᵉ argument
  `final`). N'affichez pas de « texte en cours de frappe » qui dépendrait des partiels.
- **Annulation d'écho obligatoire** : ouvrez le micro avec
  `getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })`.
  Sans elle, la voix de l'agent captée par les haut-parleurs serait prise pour une reprise de
  parole et l'agent se couperait lui-même. `startLiveSession` le fait déjà.
- `startLiveSession` streame déjà en continu : il fonctionne dans les deux modes.

### Interruption par le médecin (message `interrupted`)

Quand le médecin reprend la parole pendant que l'agent parle, le serveur arrête la réplique en
cours, cesse d'envoyer son audio et envoie `{ "type": "interrupted" }`. Votre lecteur doit
alors **vider sa file audio** : sinon les phrases déjà reçues continuent de jouer par-dessus
le médecin : `live.onInterrupted(player.flush)` avec le lecteur du SDK.

Pour une coupure perçue en moins de 100 ms, baissez aussi la voix de l'agent localement dès
qu'une trame micro est voisée (RMS PCM16 ≥ 900) pendant qu'elle joue, sans attendre le
serveur. Remettez le volume si `interrupted` n'arrive pas dans les 700 ms (toux, bruit). La
console de démo (`frontend/src/live/liveClient.ts`) fait exactement cela.

### Trois modes de session

Choisissez le mode à la création : `create_session(form_id, mode="guide")` ou
`createSession(formId, "dictee")`. Le mode `ambiant` exige le consentement du patient (ci-dessous).

| `mode` | Pour | Comportement de l'agent |
|---|---|---|
| `guide` (défaut) | téléconsultation, visite | il converse, relance et demande ce qui manque |
| `ambiant` | consultation en cabinet | il écoute en silence (mode discret dès l'ouverture) et parle au récapitulatif |
| `dictee` | compte rendu dicté | pas de conversation ni d'accusé ; seulement les questions ciblées (champ manquant ou douteux) |

Dans tous les modes, l'agent lit le récapitulatif et attend la validation vocale.

### Instance de démo ou de production

`GET /v1/hosting` → `{donnees, region, avertissement}`. Sur une instance de démonstration
(`donnees: "fictives"`, par exemple l'environnement de test hébergé en Californie), n'envoyez
aucune donnée de vrai patient ; chaque session le rappelle aussi (`donnees` dans la réponse de
création). Les données réelles ne sont acceptées que par les instances hébergées en Côte
d'Ivoire ou installées chez vous (on-premise : `deploy/onprem/README.md`).

### Consentement du patient (mode ambiant)

En mode `ambiant`, la voix du patient est captée. Conformément à la loi n° 2013-450, le patient
est informé et accepte **avant** la session ; votre backend l'atteste à la création :

```python
vtf.create_session("consultation_v1", mode="ambiant", patient_consent="oral")
```
```ts
await vtf.createSession("consultation_v1", "ambiant", undefined, { method: "oral" });
```

- Texte d'information à présenter (versionné) : `GET /v1/consent` → `{version, texte, methodes}`.
- `patient_consent.method` : `oral` (le médecin a lu le texte), `ecrit` (formulaire signé chez
  vous) ou `plateforme` (accepté dans votre logiciel) ; `obtained_at` facultatif (défaut : maintenant).
- Sans consentement, la session ambiante est refusée (422) et le refus est journalisé.
- Djeli trace la méthode, le moment et la version du texte (`consent_version` dans la réponse,
  `consent.recorded` dans le journal d'audit), **jamais l'identité du patient**.
- Patient qui refuse : n'ouvrez pas de session ambiante ; le mode `dictee` (le médecin seul
  parle) reste possible.
- Le widget `<djeli-session mode="ambiant">` affiche le texte et les boutons « Le patient
  accepte / refuse », puis envoie `patient_consent` à votre `session-url`, à transmettre tel
  quel. Consentement déjà recueilli chez vous : attribut `consent-method="ecrit"` ou `"plateforme"`.

### API publique v1 : voix, modes, contrat

- `GET /v1/voices` (`list_voices()` / `listVoices()`) : voix proposées. Passez l'`id` à la
  création : `create_session(form_id, voice="awa")`. Absent = voix par défaut ; inconnu = 422.
  L'identifiant est stable : quand une voix passe de `provisoire` à `disponible` (voix
  ivoirienne enregistrée), votre code ne change pas.
- `GET /v1/modes` (`list_modes()` / `listModes()`) : les trois modes ci-dessus.
- `GET /v1/openapi.json` : spécification OpenAPI des seules routes publiques (version
  `1.0.0`), à importer dans votre générateur de client ; `GET /v1/docs` : version interactive.
  Le protocole WebSocket est décrit dans ce document.

### Sortie FHIR R4 (QuestionnaireResponse)

Le dossier validé s'obtient au choix en JSON Djeli (défaut) ou en FHIR R4, à chaque appel :
`GET /v1/integration/sessions/{id}/result?format=fhir` (ou en-tête
`Accept: application/fhir+json`) ; SDK : `get_result(id, format="fhir")` /
`getResult(id, "fhir")`. La définition du formulaire est disponible en `Questionnaire` :
`GET /v1/integration/forms/{form_id}?format=fhir` (`get_questionnaire()` / `getQuestionnaire()`).

| Champ Djeli | Item FHIR | Réponse |
|---|---|---|
| `string` / `text` | `string` / `text` | `valueString` |
| `date` | `date` | `valueDate` (« 03/05/1982 » → `1982-05-03`) |
| `int` / `number` | `integer` / `decimal` | `valueInteger` / `valueDecimal` (« 38,5 » → 38.5) |
| `enum` | `open-choice` (answerOption en Coding) | `valueCoding`, ou `valueString` si la valeur dictée est hors liste |
| `bool` | `boolean` | `valueBoolean` (« oui » / « non ») |

- `status` : `completed` si le statut Djeli est `termine`, `in-progress` sinon. Une coupure pendant
  le récapitulatif donne `non_valide` : faites relire le dossier avant de l'enregistrer.
- Les champs non renseignés n'ont pas de réponse. Une valeur incertaine porte l'extension
  `…/fhir/StructureDefinition/confiance` (`valueCode: incertain`).
- Une valeur qui ne se convertit pas au type attendu (« début mai 1982 » pour une date) n'a pas
  de `valueDate` : le texte dicté est dans `answer[0].extension` (extension standard
  `originalText`), et l'item est marqué `…/StructureDefinition/valeur-non-convertie`.
  **Affichez ces items à relire** : sinon la valeur dictée passerait inaperçue.
- Nos deux extensions sont décrites par `GET /v1/fhir/structure-definitions` (Bundle) :
  chargez-les une fois, sinon un validateur FHIR refuse les dossiers qui les portent.
- `author.identifier` : pseudonyme du médecin s'il a été fourni ; jamais de nom. Le patient
  n'est pas désigné (`subject` absent) : reliez la réponse à votre dossier patient.
- `questionnaire` = `…/fhir/Questionnaire/{form_id}|{version}`. L'`id` du `Questionnaire` remplace
  les caractères interdits par « - » (`consultation_v1` → `consultation-v1`).

### Widget intégrable `<djeli-session>` (une ligne)

```html
<script type="module" src="https://VOTRE-DJELI/widget/djeli-session.js"></script><djeli-session session-url="/api/djeli-session" mode="guide" voice="awa"></djeli-session>
```

- `session-url` : un endpoint de **votre** backend. Il reçoit `{"mode", "voice"}` en POST
  (cookies de votre site inclus), crée la session avec votre clé API
  (`POST /v1/integration/sessions`) et renvoie la réponse telle quelle. La clé API ne
  touche jamais le navigateur.
- Variante : attributs `ws-url` et `token` si votre page a déjà le jeton éphémère.
- Le médecin clique sur **Démarrer** (le navigateur exige un geste pour ouvrir le micro).
  Le widget affiche l'état de l'agent, sa dernière phrase, les champs notés, le
  récapitulatif, et propose **Mode discret** et **Terminer**.
- Événements (remontent jusqu'à `document`) : `djeli-ready {session_id}`,
  `djeli-form-state {form}`, `djeli-awaiting-confirmation {recap}`,
  `djeli-final {statut, form}`, `djeli-error {message}`, `djeli-end`.
  Méthodes : `start()`, `stop()`.
- Ajoutez l'origine de votre site à la liste des origines autorisées de votre compte
  (le WebSocket est refusé sinon). Le micro exige HTTPS.
- Pour un script classique (sans module) : `/widget/djeli-session.iife.js`.

```js
document.querySelector("djeli-session")
  .addEventListener("djeli-final", (e) => enregistrerDossier(e.detail.form));
```

### Portail développeurs et clés de test (sandbox)

Le portail `/dev` (connexion avec votre clé API) propose le parcours « première session en
30 minutes », vos clés, vos sessions récentes, vos webhooks et le journal d'audit. Tout ce
qu'il fait passe par l'API, utilisable aussi depuis votre code :

| Route | Rôle |
|---|---|
| `GET /v1/portal/overview` | compte, quotas, consommation du jour, type de la clé utilisée |
| `GET/POST /v1/portal/keys`, `DELETE /v1/portal/keys/{id}` | lister ; créer une clé **de test** (affichée une fois) ; révoquer une clé de test |
| `GET /v1/sessions` | sessions récentes (métadonnées : statut, mode, voix, sandbox, secondes d'audio…) |
| `GET /v1/usage?days=30` | consommation par jour UTC : sessions (production, test), dossiers validés, minutes d'audio du médecin, minutes de connexion ; `usage()` dans les SDK. Suivi seulement, aucune facturation |
| `GET /v1/webhook`, `GET /v1/webhook/deliveries` | configuration (sans secret) et journal des livraisons |
| `POST /v1/webhook/test` | envoie un `webhook.test` |
| `POST /v1/webhook/deliveries/{event_id}/replay` | rejoue une livraison |

- **Clés de test** : préfixe `sbx_`. Elles ouvrent de vraies sessions, marquées
  `"sandbox": true` dans la réponse de création et dans les webhooks, qui ne consomment pas
  vos quotas de production (plafond journalier séparé). Les clés de production restent
  créées et révoquées par l'équipe Djeli ; une clé ne peut pas se révoquer elle-même.
- **Rejeu** : le corps d'origine n'est jamais conservé (il peut contenir des données
  cliniques). Le rejeu émet un nouvel événement du même type au format léger (identifiants,
  statut, `replay_of`) ; relisez ensuite le dossier avec l'endpoint de résultat. Les
  `form.updated` ne se rejouent pas.

### Quotas, chiffrement et journal d'audit (isolation par plateforme)

- **Quotas** : votre compte peut avoir un nombre de sessions par jour (remise à zéro à
  minuit UTC) et un nombre de sessions ouvertes en même temps. Au-delà, la création de
  session répond **429** avec un message explicite. Une session compte comme ouverte de sa
  création à sa clôture (ou à l'expiration de son jeton si le WebSocket n'est jamais ouvert).
- **Chiffrement par client** : le secret de votre webhook est chiffré avec une clé propre à
  votre compte, dérivée de la clé maîtresse du service.
- **Journal d'audit** : `GET /v1/audit?limit=50&before=<id>` (`audit_log()` / `auditLog()`)
  liste qui a fait quoi sur votre compte : sessions créées ou refusées (acteur `api`), clés,
  webhook et quotas modifiés par l'équipe Djeli (acteur `admin`). Métadonnées seulement :
  jamais de valeur de formulaire, de transcript, d'audio ni de secret.

### Mode discret (messages `discreet`)

Quand le médecin s'adresse au patient, envoyez `{ "type": "discreet", "on": true }`. L'agent
se tait alors : il ne répond plus, ne relance plus et n'émet plus d'accusé, mais le
formulaire continue de se remplir (`form_state`). Le serveur confirme par
`{ "type": "discreet", "on": true, "reason": "manuel" }`. Le mode est levé par
`{ "type": "discreet", "on": false }`, ou de lui-même quand le formulaire est complet : le
serveur envoie alors `reason: "recap"` et l'agent reprend la parole pour le récapitulatif.

### Latence de chaque réponse (message `metrics`)

Juste avant le premier son de chaque réponse, le serveur envoie le budget de latence du tour :

```json
{ "type": "metrics", "endpoint_to_transcript_ms": 240, "transcript_to_agent_text_ms": 310,
  "agent_text_to_audio_ms": 120, "total_ms": 670 }
```

Les étapes vont de la fin de parole détectée au transcript final, puis au premier texte de
l'agent, puis au premier son. Une étape non mesurée vaut `null` : par exemple, un tour tapé
au clavier n'a pas de fin de parole. Le message est facultatif à traiter. Il ne contient
que des durées, jamais de donnée clinique.
  `live.onSessionConfig(cb)` rejoue le mode même si vous vous abonnez après l'ouverture.

## Étape 3 — Récupérer le résultat (votre backend)
```python
result = vtf.get_result(session["session_id"])
# → { "statut": "termine", "formulaire": { ... } }
```

## Variante — être notifié par webhook (au lieu d'interroger)

Déclarez une URL **HTTPS** dans l'admin (page du compte → *Webhook*). Le secret de signature
s'affiche **une seule fois** ; « Régénérer » ouvre une période de rotation pendant laquelle
l'ancien secret reste accepté (chaque webhook porte alors deux signatures).

| Événement | Quand | Mode |
|-----------|-------|------|
| `session.completed` | formulaire validé vocalement | léger / complet |
| `session.incomplete` | limite de tours, arrêt, déconnexion (`non_valide` si pendant le récapitulatif), LLM indisponible | léger / complet |
| `form.updated` | champs remplis pendant la dictée (`data.seq` croissant) | complet uniquement |
| `webhook.test` | bouton « Envoyer un test » | — |

- **Léger** (recommandé) : `event_id`, `type`, `created_at`, `session_id`, `form_id`, `statut`.
  Aucune donnée clinique : récupérez le résultat avec `get_result()` (étape 3).
- **Complet** : ajoute `data` (formulaire final + corrections, ou champs modifiés).

**Fil de preuve.** Dans `form.updated`, chaque champ modifié porte sa source : la phrase du
médecin d'où vient la valeur, et son moment en secondes depuis l'ouverture de la session.
L'audio n'est jamais transmis.

```json
"champs": { "temperature": { "valeur": 39, "confiance": "confiant",
  "source": { "phrase": "Elle a 39 de fièvre depuis hier", "t": 42.3, "tour": 4 } } }
```

`source` vaut `null` si la valeur ne vient d'aucune phrase (cas rare). Pendant la session, le
WebSocket envoie la même information à votre interface : `{ "type": "field_source", "champs": { … } }`.
La réécoute du passage (`replay_request`) reste possible jusqu'au `final`, à partir de l'audio
gardé en mémoire, qui est ensuite purgé.

En-têtes : `X-VTF-Timestamp`, `X-VTF-Signature: v1=<hex>[,v1=<hex>]` = HMAC-SHA256 du secret sur
`"{timestamp}.{corps brut}"`, `X-VTF-Event-Id`.

```python
from voice_to_form_client import parse_webhook, WebhookSignatureError

evt = parse_webhook(SECRET, raw_body, request.headers)   # lève WebhookSignatureError
```
```ts
import { parseWebhook } from "./server";
const evt = parseWebhook(SECRET, rawBody, req.headers as Record<string, string>);
```

Règles côté récepteur (exemple complet : `examples/webhook_receiver.py`) :
- vérifier sur le **corps brut**, refuser au-delà de 5 min (rejeu, fait par le SDK) ;
- répondre **2xx en moins de 10 s**, traiter ensuite ; sinon réessais à 1 min, 5 min, 30 min,
  2 h, 12 h puis abandon (visible dans le journal de l'admin) ;
- dédoublonner par `event_id` ; pour `form.updated`, ignorer un `seq` déjà dépassé.

> **Rétention et mode léger.** Le résultat n'est conservé que `RESULT_RETENTION_SECONDS`
> (600 s par défaut, donnée de santé) : seules les livraisons de l'envoi initial et des réessais
> à 1 et 5 min trouvent encore le résultat. Un récepteur indisponible plus longtemps recevra un
> webhook dont `get_result()` répond 404 : traitez-le comme une session à refaire, ou passez en
> mode complet (les valeurs voyagent alors dans le webhook). Le serveur journalise un
> avertissement au démarrage quand la rétention ne couvre pas toute la fenêtre de réessais.

---

## Référence des endpoints

| Méthode | Endpoint | Auth | Rôle |
|--------|----------|------|------|
| POST | `/v1/integration/sessions` | `X-API-Key` | Crée une session + jeton |
| GET  | `/v1/integration/sessions/{id}/result` | `X-API-Key` | Formulaire final |
| WS   | `/v1/live/{session_id}?token=…` | jeton éphémère | Dialogue temps réel |

> `browser.ts` donne accès à tous les messages du serveur : raccourcis `onXxx`, ou
> `live.on("agent_question", cb)` pour les autres. Leur contenu est décrit dans le guide `/docs`.
