## Commencer en 30 minutes

Djeli remplit un formulaire médical pendant que le médecin parle. Votre plateforme ouvre une session, le médecin dialogue avec l'assistante dans son navigateur, puis vous récupérez le dossier validé.

1. **Votre backend** crée une session avec sa clé API et reçoit une adresse WebSocket et un jeton à usage unique.
2. **Votre page web** ouvre le micro avec ce jeton. Le plus simple est le widget `<djeli-session>`.
3. **Votre backend** récupère le dossier, prévenu par un webhook ou à la fin de la session.

La clé API reste toujours sur votre backend. Le navigateur ne voit que le jeton, valable 60 secondes et pour une seule session.

### Ce qu'il vous faut

- Une clé API. Pour les essais, créez une clé de test (préfixe `sbx_`) dans le [portail développeurs](/dev).
- Un formulaire publié sur votre compte.
- L'origine de votre site (par exemple `https://app.votre-plateforme.ci`) dans les origines autorisées de votre compte : demandez-la à l'équipe Djeli.
- Une page servie en HTTPS, ou `http://localhost` en développement : sinon le navigateur bloque le micro.

### Vérifier la clé

```bash
export DJELI_KEY="sbx_..."
curl -s https://VOTRE-DJELI/v1/integration/forms -H "X-API-Key: $DJELI_KEY"
```

```json
[{ "form_id": "consultation", "titre": "Consultation médicale" }]
```

### Données fictives ou réelles

Appelez `GET /v1/hosting` avant d'envoyer quoi que ce soit. Si `donnees` vaut `fictives`, l'instance est une démonstration : n'y dictez aucune information sur un vrai patient. La réponse de création de session porte le même champ.

## Étape 1 : créer la session

Depuis votre backend, jamais depuis le navigateur.

```bash
curl -s -X POST https://VOTRE-DJELI/v1/integration/sessions \
  -H "X-API-Key: $DJELI_KEY" -H "Content-Type: application/json" \
  -d '{"form_id": "consultation", "mode": "guide"}'
```

```python
from voice_to_form_client import VoiceToFormClient  # sdk/python/

djeli = VoiceToFormClient("https://VOTRE-DJELI", api_key=DJELI_KEY)
session = djeli.create_session("consultation", mode="guide")
```

```typescript
import { VoiceToForm } from "./server"; // sdk/typescript/server.ts

const djeli = new VoiceToForm("https://VOTRE-DJELI", process.env.DJELI_KEY!);
const session = await djeli.createSession("consultation", "guide");
```

### Paramètres

| Champ | Obligatoire | Rôle |
|---|---|---|
| `form_id` | oui | Formulaire à remplir |
| `mode` | non | `guide` (défaut), `ambiant` ou `dictee` |
| `voice` | non | Identifiant donné par `GET /v1/voices` ; absent : voix par défaut |
| `practitioner_id` | non | Pseudonyme stable du médecin, pour son lexique personnel. Jamais un nom, un e-mail ni un numéro : ils sont refusés |
| `patient_consent` | en mode `ambiant` | Accord du patient, voir « Consentement du patient » |

### Réponse (201)

| Champ | Contenu |
|---|---|
| `session_id` | À conserver : il sert à récupérer le dossier |
| `ws_url`, `token` | À transmettre au navigateur |
| `expires_at` | Fin de validité du jeton. Passé ce délai, créez une nouvelle session |
| `form_schema` | Titre et champs du formulaire, pour l'afficher |
| `mode`, `voice`, `language` | Valeurs retenues |
| `sandbox` | `true` avec une clé de test |
| `donnees` | `fictives` ou `reelles` |
| `consent_version` | Version du texte présenté au patient, ou `null` |

### Choisir le mode

| Mode | Pour | L'assistante |
|---|---|---|
| `guide` | Téléconsultation, visite | converse et demande ce qui manque |
| `ambiant` | Consultation au cabinet | écoute en silence, puis parle au récapitulatif |
| `dictee` | Compte rendu dicté | ne pose que les questions utiles |

Dans tous les modes, elle lit un récapitulatif et attend que le médecin valide à la voix.

## Étape 2 : le widget

Le widget gère le micro, la voix, les interruptions, le récapitulatif et le consentement. C'est le chemin recommandé.

### Dans votre page

```html
<script type="module" src="https://VOTRE-DJELI/widget/djeli-session.js"></script>
<djeli-session session-url="/api/djeli-session" mode="guide"></djeli-session>
```

### Dans votre backend

`session-url` désigne un point d'accès de **votre** backend. Il reçoit `mode`, `voice` et, en mode ambiant, `patient_consent`. Il crée la session et renvoie la réponse telle quelle. Vérifiez-y que l'utilisateur est bien connecté chez vous : sans ce contrôle, n'importe qui pourrait consommer vos sessions.

```python
import os
import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI()

@app.post("/api/djeli-session")
async def djeli_session(request: Request, medecin=Depends(medecin_connecte)):
    recu = await request.json()
    corps = {"form_id": "consultation"}
    for champ in ("mode", "voice", "patient_consent"):
        if recu.get(champ):
            corps[champ] = recu[champ]
    async with httpx.AsyncClient() as client:
        r = await client.post(
            "https://VOTRE-DJELI/v1/integration/sessions",
            headers={"X-API-Key": os.environ["DJELI_KEY"]},
            json=corps,
        )
    return JSONResponse(r.json(), status_code=r.status_code)
```

```javascript
app.post("/api/djeli-session", medecinConnecte, express.json(), async (req, res) => {
  const { mode, voice, patient_consent } = req.body;
  const r = await fetch("https://VOTRE-DJELI/v1/integration/sessions", {
    method: "POST",
    headers: { "X-API-Key": process.env.DJELI_KEY, "Content-Type": "application/json" },
    body: JSON.stringify({ form_id: "consultation", mode, voice, patient_consent }),
  });
  res.status(r.status).json(await r.json());
});
```

`medecin_connecte` et `medecinConnecte` représentent votre propre contrôle d'accès.

### Attributs

| Attribut | Rôle |
|---|---|
| `session-url` | Point d'accès de votre backend |
| `ws-url` et `token` | Variante : la page possède déjà le jeton |
| `mode`, `voice` | Transmis à `session-url` |
| `consent-method` | `ecrit` ou `plateforme` si l'accord du patient est déjà recueilli chez vous |

### Événements

```javascript
document.querySelector("djeli-session").addEventListener("djeli-final", (e) => {
  console.log(e.detail.statut, e.detail.form);
});
```

| Événement | Contenu de `detail` |
|---|---|
| `djeli-ready` | `session_id` |
| `djeli-form-state` | `form`, à chaque champ rempli ou modifié |
| `djeli-awaiting-confirmation` | `recap` |
| `djeli-final` | `statut`, `form` |
| `djeli-consent`, `djeli-consent-refused` | `version` du texte présenté |
| `djeli-error` | `message` |
| `djeli-end` | vide : la connexion est fermée |

Méthodes : `start()` (depuis un clic, sinon le navigateur refuse le micro) et `stop()`. Sans module ES, chargez `/widget/djeli-session.iife.js`.

## Étape 3 : récupérer le dossier

```bash
curl -s https://VOTRE-DJELI/v1/integration/sessions/$SESSION_ID/result \
  -H "X-API-Key: $DJELI_KEY"
```

```python
dossier = djeli.get_result(session["session_id"])
```

```typescript
const dossier = await djeli.getResult(session.session_id);
```

```json
{
  "statut": "termine",
  "formulaire": {
    "patient_nom": { "valeur": "Kouassi Yao", "confiance": "confiant" },
    "patient_age": { "valeur": 52, "confiance": "confiant" }
  },
  "corrections": [
    { "champ": "patient_age", "ancienne": 42, "nouvelle": 52, "type": "...", "raison": "..." }
  ],
  "alerts": []
}
```

> **Récupérez-le tout de suite.** Le dossier est une donnée de santé : il est effacé 10 minutes après la fin de la session (réglage par défaut). Ensuite, l'appel répond 404.

### Lire le statut

| Situation | `statut` | Dossier récupérable |
|---|---|---|
| Le médecin valide le récapitulatif | `termine` | oui |
| Connexion coupée, arrêt ou trop de tours de parole **pendant le récapitulatif** | `non_valide` | oui |
| Trop de tours de parole avant le récapitulatif, ou modèle indisponible | `incomplet` | oui |
| Arrêt ou coupure avant le récapitulatif | `incomplet`, par webhook seulement | non (404) |

> **`non_valide` : tous les champs requis sont remplis, mais le médecin n'a pas dit « c'est bon ».** Faites relire ce dossier dans votre interface avant de l'enregistrer. Seul `termine` indique une validation à la voix.

### Lire chaque champ

`confiance` vaut `confiant`, `incertain` ou `manquant`. Affichez les valeurs `incertain` comme à relire. Les `alerts` signalent une incohérence possible (constante hors limites, allergie et prescription) et ne modifient jamais une valeur. Si leur `reference` vaut `brouillon`, la table n'a pas encore été validée par des médecins.

## Webhooks

Un webhook vous prévient dès la fin de la session, sans interroger l'API. L'équipe Djeli enregistre votre adresse HTTPS et vous remet un secret de signature, affiché une seule fois.

| Événement | Quand |
|---|---|
| `session.completed` | Session finie avec le statut `termine` |
| `session.incomplete` | Session finie avec le statut `incomplet` ou `non_valide` |
| `form.updated` | Champs remplis pendant la session (mode complet seulement) |
| `webhook.test` | Test lancé depuis le portail |

- **Mode léger (recommandé) :** identifiants et statut, aucune donnée clinique. Appelez ensuite l'étape 3.
- **Mode complet :** ajoute `data`, avec le formulaire et les corrections.

```json
{
  "event_id": "...",
  "type": "session.completed",
  "created_at": "2026-12-17T10:42:00+00:00",
  "session_id": "...",
  "form_id": "consultation",
  "statut": "termine"
}
```

### Vérifier la signature

Chaque envoi porte `X-VTF-Timestamp`, `X-VTF-Event-Id` et `X-VTF-Signature`. La signature est un HMAC-SHA256 de `{timestamp}.{corps brut}`. Les SDK la vérifient et refusent un message de plus de 5 minutes.

```python
from voice_to_form_client import WebhookSignatureError, parse_webhook

@app.post("/hooks/djeli")
async def recevoir(request: Request, taches: BackgroundTasks):
    try:
        evt = parse_webhook(SECRET, await request.body(), request.headers)
    except WebhookSignatureError:
        raise HTTPException(401, "signature invalide")
    taches.add_task(traiter, evt)  # répondre d'abord, traiter ensuite
    return {"ok": True}
```

```typescript
import { parseWebhook } from "./server";

app.post("/hooks/djeli", express.raw({ type: "application/json" }), (req, res) => {
  try {
    const evt = parseWebhook(SECRET, req.body, req.headers as Record<string, string>);
    res.json({ ok: true });
    void traiter(evt);
  } catch {
    res.status(401).end();
  }
});
```

### Règles de réception

- Vérifiez la signature sur le **corps brut**, avant tout décodage JSON.
- Répondez en 2xx en moins de 10 secondes. Sinon Djeli réessaie après 1 min, 5 min, 30 min, 2 h puis 12 h.
- Ignorez un `event_id` déjà traité : un même envoi peut arriver deux fois.
- Pour `form.updated`, ignorez un `data.seq` inférieur au dernier reçu.

> En mode léger, un réessai tardif peut arriver après l'effacement du dossier : l'étape 3 répond alors 404. Si votre serveur peut rester indisponible plus de quelques minutes, préférez le mode complet.

## Interface sur mesure

Si le widget ne convient pas, construisez votre écran avec le SDK navigateur, `sdk/typescript/browser.ts`. Il gère le micro, la lecture de la voix et tous les messages.

```typescript
import { createAgentPlayer, startLiveSession } from "./browser";

bouton.onclick = async () => {
  const lecteur = createAgentPlayer(); // depuis un clic, sinon le son est bloqué
  try {
    const live = await startLiveSession(session.ws_url, session.token);
    live.onAgentAudio(lecteur.play);
    live.onInterrupted(lecteur.flush); // le médecin a repris la parole
    live.onFormState(afficherFormulaire);
    live.onAwaitingConfirmation((recap, alertes) => afficherRecap(recap, alertes));
    live.onFinal((formulaire, { statut }) => terminer(statut, formulaire));
    live.onError((message) => signaler(message));
    live.onClose(() => lecteur.close());
    boutonArret.onclick = () => live.stop();
  } catch (erreur) { // micro refusé, ou connexion refusée
    lecteur.close();
    signaler((erreur as Error).message);
  }
};
```

- Abonnez-vous **juste après** `startLiveSession`, sans autre `await` entre les deux. Vous recevez alors aussi ce qui est arrivé pendant la demande de micro.
- Si `startLiveSession` échoue, créez une **nouvelle session** : le jeton ne sert qu'une fois.
- Pour les autres messages du tableau ci-dessous : `live.on("agent_question", (msg) => ...)`.
- `sendText`, `setDiscreet`, `requestReplay` et `endTurn` envoient les messages correspondants.

### Sans le SDK

Parlez directement au WebSocket. Votre page doit alors gérer elle-même le micro, la lecture de la voix et les interruptions.

```javascript
const ws = new WebSocket(`${session.ws_url}?token=${encodeURIComponent(session.token)}`);
ws.binaryType = "arraybuffer";

const audio = new AudioContext(); // à créer depuis un clic
let file = [];
let suite = 0;

function jouer(octets) { // PCM 16 bits mono, 22 050 Hz
  const pcm = new Int16Array(octets);
  const tampon = audio.createBuffer(1, pcm.length, 22050);
  tampon.getChannelData(0).set(Float32Array.from(pcm, (v) => v / 32768));
  const source = audio.createBufferSource();
  source.buffer = tampon;
  source.connect(audio.destination);
  suite = Math.max(audio.currentTime, suite);
  source.start(suite);
  suite += tampon.duration;
  file.push(source);
  source.onended = () => { file = file.filter((s) => s !== source); };
}

function couper() { // le médecin a repris la parole
  file.forEach((s) => s.stop());
  file = [];
  suite = 0;
}

ws.onmessage = ({ data }) => {
  if (data instanceof ArrayBuffer) return jouer(data);
  const msg = JSON.parse(data);
  if (msg.type === "form_state") afficherFormulaire(msg.state);
  if (msg.type === "awaiting_confirmation") afficherRecap(msg.recap, msg.alerts);
  if (msg.type === "interrupted") couper();
  if (msg.type === "final") terminer(msg.statut, msg.form);
  if (msg.type === "error") signaler(msg.message);
};
```

### Micro

- Envoyez du **PCM 16 bits mono à 16 000 Hz**, en messages binaires. Le navigateur capture souvent à 48 000 Hz : convertissez, par exemple avec `createResampler` du SDK (`sdk/typescript/browser.ts`).
- Ouvrez le micro avec `echoCancellation: true`. Sans annulation d'écho, l'assistante s'entend parler et se coupe elle-même.
- Le premier message reçu est `session_config`. Si `server_vad` vaut `true`, envoyez le son **en continu, silences compris**, et n'envoyez pas `end_turn` : le serveur détecte les pauses.

### Messages que vous envoyez

| Message | Effet |
|---|---|
| binaire | Son du micro |
| `{"type": "discreet", "on": true}` | L'assistante se tait pendant que le médecin parle au patient ; `false` pour reprendre |
| `{"type": "replay_request", "champ": "motif"}` | Demande à réécouter la phrase d'où vient la valeur |
| `{"type": "user_text", "text": "..."}` | Phrase tapée au lieu d'être dite |
| `{"type": "end_turn"}` | Fin de parole, seulement si `server_vad` vaut `false` |
| `{"type": "stop"}` | Arrête la session |

### Messages que vous recevez

| `type` | Contenu |
|---|---|
| binaire | Voix de l'assistante, PCM 16 bits mono à 22 050 Hz |
| `session_config` | `server_vad` |
| `transcript` | `speaker` (`user` ou `agent`), `text`, `final` |
| `form_state` | `state` : tous les champs, avec `valeur` et `confiance` |
| `field_source` | `champs` : phrase et moment d'où vient chaque valeur |
| `agent_question` | `champ`, `kind`, `text` |
| `spelling` | `champ`, `etat` (`debut`, `relecture`, `confirme`, `abandon`), `mot` |
| `interrupted` | Videz immédiatement la file de lecture |
| `discreet` | `on`, `reason` |
| `coherence_alerts` | `alerts` apparues après une correction |
| `awaiting_confirmation` | `recap`, `corrections`, `alerts` |
| `replay_audio` | `champ`, `available`, `sample_rate`, `audio` (PCM en base64) |
| `metrics` | Durées de réponse du tour, en millisecondes |
| `backchannel` | `text` : bref acquiescement |
| `error` | `message` et parfois `code` (`llm_unavailable`) |
| `final` | `statut`, `form`, `corrections`, `alerts` |

Ignorez tout `type` inconnu : de nouveaux messages pourront être ajoutés.

## Consentement du patient

En mode `ambiant`, la voix du patient est captée. Il doit être informé et accepter **avant** la session (loi n° 2013-450). Sans `patient_consent`, la création est refusée (422).

```json
{
  "form_id": "consultation",
  "mode": "ambiant",
  "patient_consent": { "method": "oral", "obtained_at": "2026-12-17T10:30:00Z" }
}
```

| `method` | Signification |
|---|---|
| `oral` | Le médecin a lu le texte et le patient a accepté |
| `ecrit` | Formulaire signé chez vous |
| `plateforme` | Accord donné dans votre logiciel |

Le texte à présenter est fourni par `GET /v1/consent`. Le widget l'affiche et recueille la réponse lui-même. Djeli garde la méthode, la date et la version du texte, jamais l'identité du patient. Si le patient refuse, proposez le mode `dictee`, où seul le médecin parle.

## Export FHIR

Ajoutez `?format=fhir` pour recevoir du FHIR R4 au lieu du JSON Djeli.

```bash
curl -s "https://VOTRE-DJELI/v1/integration/sessions/$SESSION_ID/result?format=fhir" \
  -H "X-API-Key: $DJELI_KEY"
```

- Le dossier devient un `QuestionnaireResponse`. Le formulaire est disponible en `Questionnaire` avec `GET /v1/integration/forms/{form_id}?format=fhir`.
- `status` vaut `completed` quand le statut Djeli est `termine`, et `in-progress` sinon (`non_valide` compris).
- `subject` est absent : rattachez vous-même la réponse au bon patient.
- Chargez une fois `GET /v1/fhir/structure-definitions` dans votre serveur FHIR, sinon il peut refuser nos extensions.
- Un item marqué `valeur-non-convertie` contient le texte dicté dans une extension, par exemple « début mai » pour une date. **Affichez-le à relire**, sinon l'information passerait inaperçue.

## Erreurs et limites

Les erreurs ont la forme `{"erreur": "code", "detail": "explication"}`. Exception : un corps de requête mal formé renvoie 422 avec une liste dans `detail`.

| Code | `erreur` | Que faire |
|---|---|---|
| 401 | `non_autorise` | Vérifier l'en-tête `X-API-Key` |
| 403 | `interdit` | Action réservée à l'équipe Djeli |
| 404 | `non_trouve` | Formulaire ou session inconnus, dossier pas encore prêt ou déjà effacé |
| 422 | `validation` | Lire `detail` : voix inconnue, consentement absent |
| 429 | `quota_depasse` | Quota de sessions ou trop de requêtes : attendre, puis réessayer |
| 503 | `service_indisponible` | Réessayer plus tard |

### Le WebSocket ne s'ouvre pas

Le serveur refuse la connexion avec un code HTTP 403 dans tous les cas. Le navigateur n'en donne pas la raison : il signale seulement une fermeture `1006`. Vérifiez dans l'ordre :

1. L'origine de votre site est autorisée sur votre compte, au caractère près (`https://`, sous-domaine, port).
2. Le jeton a moins de 60 secondes et n'a jamais servi. Pour se reconnecter, il faut créer une nouvelle session.
3. Le formulaire existe toujours et le compte est actif.

### Le WebSocket se ferme pendant la session

| Code | Cause | Que faire |
|---|---|---|
| `1009` | Une trame audio dépasse 256 Ko | Envoyer l'audio par petites trames (20 à 100 ms), comme le SDK |
| `1008` | Audio envoyé plus de deux fois plus vite que le temps réel | Streamer le micro en direct ; pour un enregistrement, l'envoyer à son rythme réel |
| `1008` | Session ouverte depuis plus d'une heure | Créer une nouvelle session |

Dans ces trois cas, ce qui a été noté est gardé : le dossier est disponible avec le statut `incomplet`.

### Limites

- 120 requêtes par minute et par adresse IP (réglage par défaut).
- 50 sessions de test par jour (réglage par défaut), comptées à part de la production.
- Une session live dure au plus une heure (réglage par défaut).
- Les webhooks partent vers une adresse publique en HTTPS ; les adresses internes (10.x, 192.168.x…) sont refusées, sauf en installation sur site.
- Les quotas de production de votre compte, par jour (remis à zéro à minuit UTC) et en simultané, sont visibles dans le [portail](/dev).

## Référence de l'API

Toutes ces routes demandent l'en-tête `X-API-Key`.

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/v1/integration/forms` | Formulaires publiés |
| GET | `/v1/integration/forms/{form_id}` | Détail d'un formulaire |
| POST | `/v1/integration/sessions` | Créer une session |
| GET | `/v1/integration/sessions/{id}/result` | Récupérer le dossier |
| GET | `/v1/voices`, `/v1/modes` | Voix et modes proposés |
| GET | `/v1/hosting` | Données fictives ou réelles, région |
| GET | `/v1/consent` | Texte d'information du patient |
| GET | `/v1/fhir/structure-definitions` | Extensions FHIR |
| GET | `/v1/sessions` | Sessions récentes, sans contenu clinique |
| GET | `/v1/usage?days=30` | Consommation par jour |
| GET | `/v1/audit` | Journal d'audit |
| GET | `/v1/portal/overview` | Compte, quotas et consommation du jour |
| GET, POST | `/v1/portal/keys` | Lister les clés, créer une clé de test |
| DELETE | `/v1/portal/keys/{id}` | Révoquer une clé de test |
| GET | `/v1/webhook`, `/v1/webhook/deliveries` | Configuration et livraisons |
| POST | `/v1/webhook/test` | Envoyer un événement de test |
| POST | `/v1/webhook/deliveries/{event_id}/replay` | Rejouer une livraison, au format léger |

Le contrat OpenAPI, à importer dans un générateur de client, est servi par [/v1/openapi.json](/v1/openapi.json) ; sa version interactive par [/v1/docs](/v1/docs). Ces deux pages sont publiques.

## Avant la mise en production

- [ ] La clé API n'apparaît ni dans le navigateur, ni dans un dépôt de code.
- [ ] Votre `session-url` vérifie que l'utilisateur est connecté.
- [ ] L'origine de production est autorisée et le site est en HTTPS.
- [ ] Le dossier est récupéré dès la fin de la session, et un 404 est géré.
- [ ] Le médecin relit le dossier dans votre interface, champs `incertain` en évidence.
- [ ] La signature des webhooks est vérifiée et les doublons sont ignorés.
- [ ] En mode `ambiant`, le patient est informé avant chaque session.
- [ ] `GET /v1/hosting` répond `reelles` avant tout vrai patient.
