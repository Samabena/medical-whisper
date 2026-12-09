// Documentation d'intégration cliente — contenu de sdk/README.md + README racine,
// rendu en JSX (blocs de code copiables, onglets curl/Python/TS, URL de base réelle).
import { useMemo, useState } from "react";
import { Card, CardHeader, CodeBlock, PageHeader, Tabs } from "../components/ui";

export function DocsPage() {
  const base = useMemo(
    () => (typeof window !== "undefined" ? window.location.origin : "https://api.voice-to-form.example"),
    []
  );
  const wsBase = base.replace(/^http/, "ws");
  const [tabSession, setTabSession] = useState("curl");
  const [tabResult, setTabResult] = useState("curl");

  const curlSession = `curl -X POST ${base}/v1/integration/sessions \\
  -H "X-API-Key: $CLE_API" -H "Content-Type: application/json" \\
  -d '{"form_id": "consultation"}'
# → { session_id, ws_url, token, language, form_schema, expires_at }`;

  const pySession = `from voice_to_form_client import VoiceToFormClient

vtf = VoiceToFormClient("${base}", api_key="VOTRE_CLE")
session = vtf.create_session(form_id="consultation")
# → renvoyez session["ws_url"], session["token"], session["form_schema"] à votre frontend`;

  const tsSession = `import { VoiceToForm } from "./server";  // sdk/typescript/server.ts

const vtf = new VoiceToForm("${base}", "VOTRE_CLE");
const session = await vtf.createSession("consultation");`;

  const tsBrowser = `const ws = new WebSocket(\`\${session.ws_url}?token=\${session.token}\`);
ws.binaryType = "arraybuffer";

ws.onmessage = (e) => {
  if (e.data instanceof ArrayBuffer) return play(e.data); // voix de l'agent (PCM)
  const msg = JSON.parse(e.data);
  switch (msg.type) {
    case "transcript":             // { speaker: "user"|"agent", text, final }
      showTranscript(msg); break;
    case "form_state":             // { state: { champ: { valeur, confiance } } }
      renderForm(msg.state); break;
    case "awaiting_confirmation":  // formulaire complet : l'agent récapitule,
      showRecap(msg.recap); break; // l'utilisateur valide À LA VOIX (« oui c'est bon »)
    case "final":                  // { statut: "termine"|"incomplet", form }
      done(msg.statut, msg.form); break;
    case "interrupted":            // barge-in : couper l'audio agent en cours
      flushAudio(); break;
  }
};
// Micro : PCM 16 bits mono → ws.send(buffer) ; fin de tour : ws.send('{"type":"end_turn"}')`;

  const curlResult = `curl ${base}/v1/integration/sessions/$SESSION_ID/result \\
  -H "X-API-Key: $CLE_API"
# → { "statut": "termine", "formulaire": { "nom": { "valeur": "...", "confiance": "confiant" } } }`;

  const pyResult = `result = vtf.get_result(session["session_id"])
# → { "statut": "termine", "formulaire": { ... } }`;

  const flow = `1. VOTRE BACKEND ──POST /v1/integration/sessions (X-API-Key)──► Voice-to-Form
                ◄── { session_id, ws_url, token, language, form_schema }

2. VOTRE FRONTEND ──WS ws_url?token=…──► Voice-to-Form   (micro ↔ voix, temps réel)
                ◄── form_state (champs remplis en direct), audio de l'agent

3. VOTRE BACKEND ──GET /v1/integration/sessions/{id}/result (X-API-Key)──► formulaire final`;

  const exampleJson = `{
  "form_id": "consultation",
  "titre": "Consultation médicale",
  "langue": "fr",
  "fields": [
    { "name": "nom",  "label": "Nom du patient", "type": "string", "required": true },
    { "name": "age",  "label": "Âge", "type": "int", "required": true },
    { "name": "gravite", "label": "Gravité", "type": "enum", "required": false,
      "enum_values": ["faible", "moyenne", "élevée"] },
    { "name": "motif", "label": "Motif de consultation", "type": "text", "required": true }
  ]
}`;

  return (
    <div>
      <PageHeader
        title="Documentation d'intégration"
        sub="Intégrez le remplissage vocal en moins de 30 minutes — sans jamais exposer votre clé API au navigateur."
      />

      <Card>
        <CardHeader title="Le modèle d'intégration" sub="Server-to-server + jeton éphémère." />
        <div className="card-body doc-section">
          <div className="doc-flow">{flow}</div>
          <p>
            La <strong>clé API</strong> reste sur votre backend (étapes 1 et 3). Le{" "}
            <strong>jeton</strong> (court, ~60 s, usage unique) autorise une seule session
            WebSocket côté frontend (étape 2). Votre frontend n'a jamais connaissance de la clé.
          </p>
        </div>
      </Card>

      <Card>
        <CardHeader title="Étape 1 — Démarrer une session" sub="Depuis VOTRE backend, avec la clé API du compte." />
        <div className="card-body doc-section">
          <Tabs
            active={tabSession}
            onChange={setTabSession}
            tabs={[{ key: "curl", label: "curl" }, { key: "python", label: "Python" }, { key: "ts", label: "TypeScript" }]}
          />
          {tabSession === "curl" && <CodeBlock language="bash" code={curlSession} />}
          {tabSession === "python" && <CodeBlock language="python" code={pySession} />}
          {tabSession === "ts" && <CodeBlock language="typescript" code={tsSession} />}
          <p>
            Les SDK Python (<span className="code-pill">sdk/python/voice_to_form_client.py</span>) et
            TypeScript (<span className="code-pill">sdk/typescript/server.ts</span>) sont livrés dans le dépôt.
          </p>
        </div>
      </Card>

      <Card>
        <CardHeader title="Étape 2 — Dialogue vocal temps réel" sub="Depuis VOTRE frontend, avec le jeton éphémère." />
        <div className="card-body doc-section">
          <CodeBlock language="typescript" code={tsBrowser} />
          <h3>Messages WebSocket</h3>
          <div style={{ overflowX: "auto" }}>
            <table className="table">
              <thead><tr><th>Message</th><th>Sens</th><th>Rôle</th></tr></thead>
              <tbody>
                <tr><td><span className="code-pill">binaire</span></td><td>↔</td><td>Audio micro (PCM 16 bits mono) / voix de l'agent</td></tr>
                <tr><td><span className="code-pill">end_turn</span></td><td>→</td><td>Fin de parole utilisateur (finalise le tour STT)</td></tr>
                <tr><td><span className="code-pill">user_text</span></td><td>→</td><td>Tour de parole tapé (test/dev, sans micro)</td></tr>
                <tr><td><span className="code-pill">stop</span></td><td>→</td><td>Clôture volontaire de la session</td></tr>
                <tr><td><span className="code-pill">transcript</span></td><td>←</td><td>Texte reconnu (user) ou prononcé (agent)</td></tr>
                <tr><td><span className="code-pill">form_state</span></td><td>←</td><td>{"État du formulaire { champ: { valeur, confiance } }"}</td></tr>
                <tr><td><span className="code-pill">awaiting_confirmation</span></td><td>←</td><td>Formulaire complet : récapitulatif vocal, l'utilisateur confirme ou corrige à la voix</td></tr>
                <tr><td><span className="code-pill">final</span></td><td>←</td><td>Fin de session (statut <em>termine</em> ou <em>incomplet</em>) + formulaire</td></tr>
                <tr><td><span className="code-pill">interrupted</span></td><td>←</td><td>Barge-in : vider la file audio de l'agent</td></tr>
              </tbody>
            </table>
          </div>
          <p>
            URL WebSocket : <span className="code-pill">{wsBase}/v1/live/{"{session_id}"}?token=…</span> —
            fermeture <span className="code-pill">4401</span> jeton invalide/expiré/rejoué,{" "}
            <span className="code-pill">4403</span> origine refusée, <span className="code-pill">4404</span> session introuvable.
          </p>
        </div>
      </Card>

      <Card>
        <CardHeader title="Étape 3 — Récupérer le résultat" sub="Depuis VOTRE backend. Rétention courte : récupérez le résultat rapidement (purge PHI)." />
        <div className="card-body doc-section">
          <Tabs
            active={tabResult}
            onChange={setTabResult}
            tabs={[{ key: "curl", label: "curl" }, { key: "python", label: "Python" }]}
          />
          {tabResult === "curl" && <CodeBlock language="bash" code={curlResult} />}
          {tabResult === "python" && <CodeBlock language="python" code={pyResult} />}
        </div>
      </Card>

      <Card>
        <CardHeader title="Référence des endpoints" />
        <div className="card-body doc-section" style={{ overflowX: "auto" }}>
          <table className="table">
            <thead><tr><th>Méthode</th><th>Endpoint</th><th>Auth</th><th>Rôle</th></tr></thead>
            <tbody>
              <tr><td>GET</td><td><span className="code-pill">/v1/integration/forms</span></td><td>X-API-Key</td><td>Formulaires publiés du compte</td></tr>
              <tr><td>GET</td><td><span className="code-pill">/v1/integration/forms/{"{form_id}"}</span></td><td>X-API-Key</td><td>Schéma d'un formulaire publié</td></tr>
              <tr><td>POST</td><td><span className="code-pill">/v1/integration/sessions</span></td><td>X-API-Key</td><td>Crée une session + jeton éphémère</td></tr>
              <tr><td>GET</td><td><span className="code-pill">/v1/integration/sessions/{"{id}"}/result</span></td><td>X-API-Key</td><td>Formulaire final</td></tr>
              <tr><td>WS</td><td><span className="code-pill">/v1/live/{"{session_id}"}?token=…</span></td><td>jeton éphémère</td><td>Dialogue temps réel</td></tr>
            </tbody>
          </table>

          <h3>Statuts &amp; codes d'erreur</h3>
          <table className="table">
            <thead><tr><th>Code</th><th>Sens</th></tr></thead>
            <tbody>
              <tr><td><span className="code-pill">termine</span></td><td>Champs requis complétés et validés vocalement par l'utilisateur</td></tr>
              <tr><td><span className="code-pill">incomplet</span></td><td>Clôture après trop de tours (champs requis à vérifier)</td></tr>
              <tr><td><span className="code-pill">401 non_autorise</span></td><td>Clé API / jeton invalide</td></tr>
              <tr><td><span className="code-pill">404 non_trouve</span></td><td>Formulaire / session inconnu</td></tr>
              <tr><td><span className="code-pill">422 validation</span></td><td>Requête invalide</td></tr>
              <tr><td><span className="code-pill">429 quota_depasse</span></td><td>Limite de débit</td></tr>
              <tr><td><span className="code-pill">503 service_indisponible</span></td><td>Modèle / LLM injoignable</td></tr>
            </tbody>
          </table>
        </div>
      </Card>

      <Card>
        <CardHeader title="Formulaires par JSON" sub="Le même JSON sert à créer un formulaire (page Formulaires → Nouveau → onglet JSON) et à l'exporter." />
        <div className="card-body doc-section">
          <CodeBlock language="json" code={exampleJson} />
          <p>
            Types de champ : <span className="code-pill">string</span>, <span className="code-pill">text</span>,{" "}
            <span className="code-pill">date</span>, <span className="code-pill">int</span>,{" "}
            <span className="code-pill">number</span>, <span className="code-pill">enum</span> (exige{" "}
            <span className="code-pill">enum_values</span>), <span className="code-pill">bool</span>.
            Les <span className="code-pill">name</span> doivent être uniques ; <span className="code-pill">langue</span>{" "}
            vaut <span className="code-pill">fr</span>, <span className="code-pill">en</span> ou{" "}
            <span className="code-pill">null</span> (langue du compte).
          </p>
        </div>
      </Card>

      <Card>
        <CardHeader title="Données de santé" />
        <div className="card-body doc-section">
          <p>
            Aucune persistance d'audio ni de transcript. La base ne stocke que des métadonnées
            (comptes, clés, formulaires, usage). Le formulaire final est purgé après une rétention
            courte — récupérez-le sans attendre après le message <span className="code-pill">final</span>.
          </p>
        </div>
      </Card>
    </div>
  );
}
