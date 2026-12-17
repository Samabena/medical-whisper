// API-24.3 — Portail développeurs. La plateforme s'y connecte avec SA clé API (comme la
// console de démo) : vue d'ensemble, parcours « première session en 30 minutes », clés
// sandbox en libre-service, sessions récentes, webhooks (journal, test, rejeu), audit.
// Aucune donnée clinique n'apparaît ici : seulement des métadonnées.
import { useCallback, useEffect, useState } from "react";
import {
  portalApi,
  type PortalAuditEvent,
  type PortalDelivery,
  type PortalKey,
  type PortalOverview,
  type PortalSession,
  type PortalUsage,
} from "../api/client";
import { AdminLink, Logo } from "../components/Brand";
import "../demo/demo.css";
import "../demo/portal.css";

const KEY_STORAGE = "djeli-portal-key";
type Onglet = "demarrer" | "cles" | "sessions" | "conso" | "webhooks" | "audit";
const ONGLETS: [Onglet, string][] = [
  ["demarrer", "Démarrer"], ["cles", "Clés"], ["sessions", "Sessions"], ["conso", "Consommation"], ["webhooks", "Webhooks"], ["audit", "Journal"],
];

const date = (iso: string) => new Date(iso).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
const errMsg = (e: unknown) => (e instanceof Error ? e.message : "Erreur inattendue.");

function Code({ children }: { children: string }) {
  const [copie, setCopie] = useState(false);
  return (
    <div className="djp-code">
      <button type="button" className="djp-copy" onClick={() => {
        void navigator.clipboard?.writeText(children).then(() => { setCopie(true); setTimeout(() => setCopie(false), 1500); });
      }}>{copie ? "Copié" : "Copier"}</button>
      {children}
    </div>
  );
}

function SecretUneFois({ cle, onClose }: { cle: PortalKey; onClose: () => void }) {
  return (
    <div className="djp-secret" role="status">
      <p style={{ fontWeight: 600 }}>Copiez cette clé maintenant : elle ne sera plus affichée.</p>
      <Code>{cle.cle_en_clair ?? ""}</Code>
      <div><button type="button" className="dj-btn dj-btn-ghost" onClick={onClose}>C'est noté</button></div>
    </div>
  );
}

export function DeveloperPortalPage() {
  const [apiKey, setApiKey] = useState(() => sessionStorage.getItem(KEY_STORAGE) ?? "");
  const [saisie, setSaisie] = useState("");
  const [onglet, setOnglet] = useState<Onglet>("demarrer");
  const [vue, setVue] = useState<PortalOverview | null>(null);
  const [cles, setCles] = useState<PortalKey[]>([]);
  const [nouvelle, setNouvelle] = useState<PortalKey | null>(null);
  const [sessions, setSessions] = useState<PortalSession[]>([]);
  const [webhook, setWebhook] = useState<Awaited<ReturnType<typeof portalApi.webhook>>>(null);
  const [livraisons, setLivraisons] = useState<PortalDelivery[]>([]);
  const [audit, setAudit] = useState<PortalAuditEvent[]>([]);
  const [conso, setConso] = useState<PortalUsage | null>(null);
  const [erreur, setErreur] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const base = window.location.origin;

  const charger = useCallback(async (k: string) => {
    setErreur(null);
    try {
      const v = await portalApi.overview(k);
      setVue(v);
      const [c, s, a, u] = await Promise.all([
        portalApi.keys(k), portalApi.sessions(k), portalApi.audit(k), portalApi.usage(k, 30),
      ]);
      setCles(c); setSessions(s); setAudit(a.events); setConso(u);
      if (v.webhooks_disponibles) {
        const [w, l] = await Promise.all([portalApi.webhook(k), portalApi.deliveries(k)]);
        setWebhook(w); setLivraisons(l);
      }
    } catch (e) {
      setErreur(errMsg(e));
      if (String(errMsg(e)).match(/clé|key|invalide|manquante/i)) { sessionStorage.removeItem(KEY_STORAGE); setApiKey(""); }
    }
  }, []);

  useEffect(() => { if (apiKey) void charger(apiKey); }, [apiKey, charger]);

  const action = async (f: () => Promise<unknown>, ok?: string) => {
    setErreur(null); setInfo(null);
    try { await f(); if (ok) setInfo(ok); await charger(apiKey); } catch (e) { setErreur(errMsg(e)); }
  };

  if (!apiKey) {
    return (
      <div className="dj">
        <header className="dj-header">
          <span className="dj-brand"><Logo /> djeli</span>
          <span style={{ flex: 1 }} />
          <a className="dj-btn dj-btn-ghost" href="/docs">Documentation</a>
          <AdminLink />
        </header>
        <div className="dj-setup">
          <form className="dj-setup-card" onSubmit={(e) => { e.preventDefault(); const k = saisie.trim(); sessionStorage.setItem(KEY_STORAGE, k); setApiKey(k); }}>
            <span className="dj-kicker">Portail développeurs</span>
            <h1>Branchez Djeli à votre plateforme.</h1>
            <p className="dj-lead">Entrez une clé API de votre compte pour gérer vos clés de test, suivre vos sessions et vos webhooks.</p>
            {erreur && <p className="dj-note" role="alert" style={{ color: "var(--laterite-texte)" }}>{erreur}</p>}
            <div>
              <label className="dj-label" htmlFor="djp-key">Clé API</label>
              <input id="djp-key" className="dj-input" type="password" autoComplete="off" value={saisie} onChange={(e) => setSaisie(e.target.value)} />
            </div>
            <p className="dj-note">La clé reste dans cet onglet (stockage de session) et n'est envoyée qu'à ce serveur.</p>
            <div><button type="submit" className="dj-btn dj-btn-primary" disabled={!saisie.trim()}>Entrer</button></div>
          </form>
        </div>
      </div>
    );
  }

  const sandbox = vue?.cle.sandbox;
  return (
    <div className="dj">
      <header className="dj-header">
        <span className="dj-brand"><Logo /> djeli <span className="dj-kicker">développeurs</span></span>
        {vue && <span className="dj-pill dj-pill-neutral">{vue.compte.nom}</span>}
        {vue && <span className={`dj-pill ${sandbox ? "dj-pill-rec" : "dj-pill-ok"}`}>{sandbox ? "Clé de test" : "Clé de production"}</span>}
        <span style={{ flex: 1 }} />
        <AdminLink />
        <a className="dj-btn dj-btn-ghost" href="/docs">Documentation</a>
        <a className="dj-btn dj-btn-ghost" href="/v1/docs" target="_blank" rel="noreferrer">Référence API</a>
        <button type="button" className="dj-btn dj-btn-ghost" onClick={() => { sessionStorage.removeItem(KEY_STORAGE); setApiKey(""); setVue(null); }}>Changer de clé</button>
      </header>
      <nav className="djp-tabs" role="tablist" aria-label="Sections du portail">
        {ONGLETS.map(([id, label]) => (
          <button key={id} type="button" role="tab" className="djp-tab" aria-selected={onglet === id} onClick={() => setOnglet(id)}>{label}</button>
        ))}
      </nav>
      <main className="djp-body">
        {erreur && <div className="dj-alert" role="alert"><p className="msg">{erreur}</p></div>}
        {info && <div className="dj-recap" role="status"><p>{info}</p></div>}
        {nouvelle && <SecretUneFois cle={nouvelle} onClose={() => setNouvelle(null)} />}

        {vue && (
          <div className="djp-stats">
            <div className="djp-stat"><div className="n">{vue.aujourd_hui.sessions}{vue.quotas.sessions_par_jour != null && <span className="dj-note"> / {vue.quotas.sessions_par_jour}</span>}</div><div className="l">sessions aujourd'hui</div></div>
            <div className="djp-stat"><div className="n">{vue.aujourd_hui.ouvertes}{vue.quotas.sessions_simultanees != null && <span className="dj-note"> / {vue.quotas.sessions_simultanees}</span>}</div><div className="l">ouvertes en ce moment</div></div>
            <div className="djp-stat"><div className="n">{vue.aujourd_hui.sessions_sandbox}<span className="dj-note"> / {vue.quotas.sandbox_par_jour}</span></div><div className="l">sessions de test aujourd'hui</div></div>
          </div>
        )}

        {onglet === "demarrer" && (
          <ol className="djp-steps">
            <li>
              <h3>Prenez une clé de test</h3>
              <p className="dj-note">Les clés de test (préfixe <code className="djp-mono">sbx_</code>) ouvrent de vraies sessions, marquées <code className="djp-mono">sandbox</code>, sans toucher à vos quotas de production. Gardez-la côté serveur : elle ne doit jamais atteindre le navigateur.</p>
              <div><button type="button" className="dj-btn dj-btn-primary" onClick={() => void action(async () => setNouvelle(await portalApi.createSandboxKey(apiKey, "Démarrage")))}>Créer une clé de test</button></div>
              <Code>{`export DJELI_KEY="sbx_…"   # la clé affichée une seule fois`}</Code>
            </li>
            <li>
              <h3>Choisissez un formulaire et ouvrez une session</h3>
              <p className="dj-note">Depuis votre backend. La réponse contient <code className="djp-mono">ws_url</code> et un jeton éphémère à usage unique.</p>
              <Code>{`curl -s ${base}/v1/integration/forms -H "X-API-Key: $DJELI_KEY"

curl -s -X POST ${base}/v1/integration/sessions \\
  -H "X-API-Key: $DJELI_KEY" -H "Content-Type: application/json" \\
  -d '{"form_id": "consultation_v1", "mode": "guide", "voice": "awa"}'`}</Code>
            </li>
            <li>
              <h3>Faites parler le médecin dans le navigateur</h3>
              <p className="dj-note">Le plus simple : le widget, en une ligne. <code className="djp-mono">session-url</code> pointe vers un endpoint de votre backend qui crée la session (étape 2) et renvoie sa réponse. Ajoutez l'origine de votre site aux origines autorisées de votre compte.</p>
              <Code>{`<script type="module" src="${base}/widget/djeli-session.js"></script><djeli-session session-url="/api/djeli-session" mode="guide" voice="awa"></djeli-session>`}</Code>
              <p className="dj-note">Interface sur mesure, consentement du patient, webhooks, erreurs : voir la <a href="/docs">documentation</a>. Pour essayer sans coder : la <a href="/demo">console live</a>.</p>
            </li>
            <li>
              <h3>Recevez le dossier validé</h3>
              <p className="dj-note">À la validation vocale, Djeli envoie <code className="djp-mono">session.completed</code> à votre webhook (signé). Récupérez ensuite le formulaire :</p>
              <Code>{`curl -s ${base}/v1/integration/sessions/$SESSION_ID/result -H "X-API-Key: $DJELI_KEY"`}</Code>
              <p className="dj-note">Votre dossier patient parle FHIR ? Ajoutez <code className="djp-mono">?format=fhir</code> : vous recevez un QuestionnaireResponse R4.</p>
              {vue?.webhooks_disponibles && (webhook
                ? <div><button type="button" className="dj-btn dj-btn-ghost" onClick={() => void action(() => portalApi.testWebhook(apiKey), "Événement webhook.test envoyé : voyez l'onglet Webhooks.")}>Envoyer un webhook de test à {webhook.hote}</button></div>
                : <p className="dj-note">Pas encore de webhook : demandez sa configuration (URL HTTPS) à l'équipe Djeli.</p>)}
            </li>
          </ol>
        )}

        {onglet === "cles" && (
          <section className="dj-panel">
            <div className="dj-panel-head">
              <h2>Clés API</h2>
              <button type="button" className="dj-btn dj-btn-primary" onClick={() => void action(async () => setNouvelle(await portalApi.createSandboxKey(apiKey, "Clé de test")))}>Nouvelle clé de test</button>
            </div>
            <p className="dj-note">Les clés de production se créent et se révoquent avec l'équipe Djeli.</p>
            <div className="djp-scroll">
              <table className="djp-table">
                <thead><tr><th>Clé</th><th>Libellé</th><th>Type</th><th>Créée</th><th>État</th><th /></tr></thead>
                <tbody>
                  {cles.map((k) => (
                    <tr key={k.id}>
                      <td><code>{k.cle_masquee}</code>{k.courante && <span className="dj-note"> (celle-ci)</span>}</td>
                      <td>{k.label}</td>
                      <td><span className={`djp-tag ${k.sandbox ? "sbx" : ""}`}>{k.sandbox ? "test" : "production"}</span></td>
                      <td>{date(k.cree_a)}</td>
                      <td><span className={`djp-tag ${k.actif ? "ok" : "ko"}`}>{k.actif ? "active" : "révoquée"}</span></td>
                      <td>{k.sandbox && k.actif && !k.courante && (
                        <button type="button" className="dj-btn dj-btn-ghost" onClick={() => void action(() => portalApi.revokeKey(apiKey, k.id), "Clé révoquée.")}>Révoquer</button>
                      )}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {onglet === "sessions" && (
          <section className="dj-panel">
            <div className="dj-panel-head"><h2>Sessions récentes</h2><button type="button" className="dj-btn dj-btn-ghost" onClick={() => void charger(apiKey)}>Actualiser</button></div>
            <p className="dj-note">Métadonnées seulement : le contenu des dossiers ne transite que par votre webhook et l'endpoint de résultat.</p>
            <div className="djp-scroll">
              <table className="djp-table">
                <thead><tr><th>Créée</th><th>Session</th><th>Formulaire</th><th>Mode</th><th>Statut</th><th>Épellations</th><th>Corrections</th></tr></thead>
                <tbody>
                  {sessions.length === 0 && <tr><td colSpan={7} className="dj-note">Aucune session pour l'instant.</td></tr>}
                  {sessions.map((s) => (
                    <tr key={s.session_id}>
                      <td>{date(s.cree_a)}</td>
                      <td><code>{s.session_id.slice(0, 8)}…</code> {s.sandbox && <span className="djp-tag sbx">test</span>}</td>
                      <td>{s.form_id}</td><td>{s.mode}</td>
                      <td><span className={`djp-tag ${s.statut === "completed" ? "ok" : ""}`}>{s.statut}</span></td>
                      <td>{s.epellations}</td><td>{s.corrections}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {onglet === "conso" && conso && (
          <section className="dj-panel">
            <div className="dj-panel-head"><h2>Consommation · 30 derniers jours</h2></div>
            <p className="dj-note">Suivi seulement, aucune facturation. Minutes d'audio : voix du médecin reçue par Djeli. Minutes de connexion : durée des sessions ouvertes. Jours en UTC.</p>
            <div className="djp-stats">
              <div className="djp-stat"><div className="n">{conso.total.sessions}</div><div className="l">sessions de production</div></div>
              <div className="djp-stat"><div className="n">{conso.total.validees}</div><div className="l">dossiers validés à la voix</div></div>
              <div className="djp-stat"><div className="n">{conso.total.minutes_audio.toLocaleString("fr-FR")}</div><div className="l">minutes d'audio</div></div>
              <div className="djp-stat"><div className="n">{conso.total.sessions_sandbox}</div><div className="l">sessions de test</div></div>
            </div>
            <div className="djp-scroll">
              <table className="djp-table">
                <thead><tr><th>Jour</th><th>Sessions</th><th>Test</th><th>Validées</th><th>Min. audio</th><th>Min. connexion</th></tr></thead>
                <tbody>
                  {[...conso.jours].reverse().filter((j) => j.sessions || j.sessions_sandbox).map((j) => (
                    <tr key={j.jour}>
                      <td>{new Date(`${j.jour}T00:00:00Z`).toLocaleDateString("fr-FR", { timeZone: "UTC" })}</td>
                      <td>{j.sessions}</td><td>{j.sessions_sandbox}</td><td>{j.validees}</td>
                      <td>{j.minutes_audio.toLocaleString("fr-FR")}</td><td>{j.minutes_connexion.toLocaleString("fr-FR")}</td>
                    </tr>
                  ))}
                  {conso.total.sessions + conso.total.sessions_sandbox === 0 && <tr><td colSpan={6} className="dj-note">Aucune session sur la période.</td></tr>}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {onglet === "webhooks" && (
          <section className="dj-panel">
            <div className="dj-panel-head">
              <h2>Webhooks</h2>
              {webhook && <button type="button" className="dj-btn dj-btn-ghost" onClick={() => void action(() => portalApi.testWebhook(apiKey), "Événement webhook.test envoyé.")}>Envoyer un test</button>}
            </div>
            {!vue?.webhooks_disponibles ? <p className="dj-note">Les webhooks ne sont pas activés sur ce serveur.</p>
              : !webhook ? <p className="dj-note">Aucun webhook configuré : demandez-le à l'équipe Djeli (URL HTTPS).</p>
              : <p className="dj-note">Vers <strong>{webhook.hote}</strong> · mode {webhook.mode} · {webhook.events.join(", ")}{webhook.actif ? "" : " · désactivé"}</p>}
            <p className="dj-note">Le rejeu envoie un nouvel événement au format léger (identifiants et statut, champ <code className="djp-mono">replay_of</code>) : relisez le dossier avec l'endpoint de résultat.</p>
            <div className="djp-scroll">
              <table className="djp-table">
                <thead><tr><th>Créé</th><th>Événement</th><th>Statut</th><th>Tentatives</th><th>Dernière erreur</th><th /></tr></thead>
                <tbody>
                  {livraisons.length === 0 && <tr><td colSpan={6} className="dj-note">Aucune livraison.</td></tr>}
                  {livraisons.map((d) => (
                    <tr key={d.event_id}>
                      <td>{date(d.cree_a)}</td>
                      <td>{d.event_type}<br /><code>{d.event_id}</code></td>
                      <td><span className={`djp-tag ${d.statut === "delivered" ? "ok" : d.statut === "abandoned" ? "ko" : ""}`}>{d.statut}</span></td>
                      <td>{d.tentatives}</td><td>{d.derniere_erreur || "—"}</td>
                      <td>{d.event_type !== "form.updated" && (
                        <button type="button" className="dj-btn dj-btn-ghost" onClick={() => void action(() => portalApi.replay(apiKey, d.event_id), "Livraison rejouée.")}>Rejouer</button>
                      )}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {onglet === "audit" && (
          <section className="dj-panel">
            <div className="dj-panel-head"><h2>Journal d'audit</h2></div>
            <p className="dj-note">Qui a fait quoi sur votre compte : vos appels (api) et l'équipe Djeli (admin). Jamais de contenu clinique ni de secret.</p>
            <div className="djp-scroll">
              <table className="djp-table">
                <thead><tr><th>Quand</th><th>Action</th><th>Acteur</th><th>Cible</th><th>Détails</th></tr></thead>
                <tbody>
                  {audit.map((e) => (
                    <tr key={e.id}>
                      <td>{date(e.at)}</td><td><code>{e.action}</code></td><td>{e.acteur}</td>
                      <td><code>{e.cible}</code></td>
                      <td className="djp-mono">{Object.entries(e.details).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : String(v)}`).join(" · ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
