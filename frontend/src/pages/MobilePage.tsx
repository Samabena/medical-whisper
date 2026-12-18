// PROD-23.3 — PWA mobile, mode guidé : visites à domicile et centres de santé.
// Écran d'après l'artboard « Mobile » du design lab. Comme la console de démo, elle passe par
// l'API d'intégration publique (clé → session → jeton éphémère → WebSocket).
// Rien de la consultation n'est stocké sur le téléphone (le service worker ne met en cache que
// l'interface) ; la clé API reste dans la session de l'onglet.
import { useEffect, useRef, useState } from "react";
import { integrationApi } from "../api/client";
import type { FieldDef } from "../api/types";
import { startLive, type FormStateMap, type LiveSession } from "../live/liveClient";
import "../demo/mobile.css";

const ASSISTANTE = "Awa";
const KEY_STORAGE = "djeli-demo-key";

type Status = "setup" | "connecting" | "live" | "confirming" | "done";

const shown = (v: unknown) => (v == null || v === "" ? null : Array.isArray(v) ? v.join(", ") : String(v));
const norm = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

/** « Yao Koffi » d'après les champs nom / prénom déjà notés (pas ceux du médecin). */
function patientName(fields: FieldDef[], state: FormStateMap): string | null {
  let nom: string | null = null;
  let prenom: string | null = null;
  for (const f of fields) {
    const mots = new Set(norm(`${f.name} ${f.label}`).split(/[^a-z]+/));
    if (mots.has("medecin") || mots.has("praticien") || mots.has("contact")) continue;
    const v = shown(state[f.name]?.valeur);
    if (!v || state[f.name]?.confiance === "manquant") continue;
    if (mots.has("prenom") || mots.has("first")) prenom ??= v;
    else if (mots.has("nom") || mots.has("name")) nom ??= v;
  }
  return [prenom, nom].filter(Boolean).join(" ") || null;
}

function Bars() {
  const h = [8, 18, 26, 14, 22, 10];
  return (
    <svg width="72" height="36" viewBox="0 0 56 28" aria-hidden="true">
      {h.map((v, i) => <rect key={i} x={i * 9} y={(28 - v) / 2} width="4" height={v} rx="2" fill="#F6F1E8" />)}
    </svg>
  );
}

export function MobilePage() {
  const [apiKey, setApiKey] = useState(() => sessionStorage.getItem(KEY_STORAGE) ?? "");
  const [forms, setForms] = useState<{ form_id: string; titre: string }[]>([]);
  const [formId, setFormId] = useState("");
  const [status, setStatus] = useState<Status>("setup");
  const [error, setError] = useState<string | null>(null);
  const [titre, setTitre] = useState("");
  const [fields, setFields] = useState<FieldDef[]>([]);
  const [state, setState] = useState<FormStateMap>({});
  const [agentText, setAgentText] = useState("");
  const [userText, setUserText] = useState("");
  const [userLive, setUserLive] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [level, setLevel] = useState(0);
  const [question, setQuestion] = useState(false);
  const [muted, setMuted] = useState(false);
  const [discreet, setDiscreet] = useState(false);
  const [recap, setRecap] = useState<string | null>(null);
  const [finalStatut, setFinalStatut] = useState<string | null>(null);
  const sessionRef = useRef<LiveSession | null>(null);
  const agentFin = useRef(true); // la prochaine phrase de l'agent ouvre une nouvelle réplique

  useEffect(() => () => sessionRef.current?.stop(), []);

  const [avertissement, setAvertissement] = useState<string | null>(null);

  const loadForms = async () => {
    setError(null);
    try {
      const f = await integrationApi.listForms(apiKey.trim());
      sessionStorage.setItem(KEY_STORAGE, apiKey.trim());
      // OPS-25.2 : sur une instance de démo, rappel de ne dicter aucun vrai patient.
      integrationApi.hosting(apiKey.trim()).then((h) => setAvertissement(h.avertissement)).catch(() => setAvertissement(null));
      setForms(f);
      setFormId(f[0]?.form_id ?? "");
      if (f.length === 0) setError("Aucun formulaire publié pour cette clé.");
    } catch (e: any) {
      setError(e?.message ?? "Clé invalide ou serveur injoignable.");
    }
  };

  const start = async () => {
    setError(null);
    setStatus("connecting");
    setState({}); setAgentText(""); setUserText(""); setRecap(null); setFinalStatut(null);
    setQuestion(false); setMuted(false); setDiscreet(false);
    try {
      const info = await integrationApi.createSession(apiKey.trim(), formId, "guide");
      setTitre(info.form_schema.titre || formId);
      setFields(info.form_schema.fields || []);
      sessionRef.current = await startLive(info.ws_url, info.token, {
        onTranscript: (speaker, text, final) => {
          if (!text) return;
          if (speaker === "agent") {
            setAgentText((prev) => (agentFin.current ? text : `${prev} ${text}`));
            agentFin.current = false;
          } else {
            setUserText(text);
            setUserLive(!final);
            if (final) setQuestion(false); // la question a reçu sa réponse
          }
        },
        onAgentSpeaking: (v) => {
          setSpeaking(v);
          if (!v) agentFin.current = true;
        },
        onQuestion: () => setQuestion(true),
        onFormState: setState,
        onAwaitingConfirmation: (r) => { setStatus("confirming"); setRecap(r || "Récapitulatif prêt."); },
        onFinal: (statut, form) => { setState(form); setFinalStatut(statut); setStatus("done"); },
        onDiscreet: (on) => setDiscreet(on),
        onMicLevel: (l) => setLevel(l),
        onError: (m) => setError(m),
        onClose: () => setStatus((s) => (s === "setup" ? s : "done")),
      });
      setStatus("live");
    } catch (e: any) {
      setStatus("setup");
      setError(e?.message ?? "Démarrage impossible.");
    }
  };

  const stop = () => {
    sessionRef.current?.stop();
    setStatus("done");
  };

  const toggleMute = () => {
    const m = !muted;
    sessionRef.current?.setMuted(m);
    setMuted(m);
  };

  const passer = () => {
    sessionRef.current?.sendText("plus tard"); // question reportée en fin de consultation
    setQuestion(false);
  };

  if (status === "setup" || status === "connecting") {
    return (
      <main className="djm">
        <div className="stage" style={{ marginTop: 24 }}>
          <div className="orb"><Bars /></div>
          <h1 className="question">Djeli</h1>
          <p className="sub" style={{ textAlign: "center" }}>
            {ASSISTANTE} remplit le dossier pendant que vous parlez avec votre patient.
          </p>
        </div>
        {error && <p className="erreur" role="alert">{error}</p>}
        {avertissement && <p className="sub" role="note" style={{ textAlign: "center", fontWeight: 600 }}>{avertissement}</p>}
        <div>
          <label htmlFor="djm-key">Clé API du centre</label>
          <input id="djm-key" type="password" autoComplete="off" value={apiKey} onChange={(e) => setApiKey(e.target.value)} />
        </div>
        {forms.length > 0 && (
          <div>
            <label htmlFor="djm-form">Formulaire</label>
            <select id="djm-form" value={formId} onChange={(e) => setFormId(e.target.value)}>
              {forms.map((f) => <option key={f.form_id} value={f.form_id}>{f.titre}</option>)}
            </select>
          </div>
        )}
        <div className="actions">
          {forms.length === 0 ? (
            <button type="button" className="pill plein" style={{ flex: 1 }} onClick={loadForms} disabled={!apiKey.trim()}>
              Continuer
            </button>
          ) : (
            <button type="button" className="pill plein" style={{ flex: 1 }} onClick={() => void start()} disabled={!formId || status === "connecting"}>
              {status === "connecting" ? "Connexion…" : "Commencer la consultation"}
            </button>
          )}
        </div>
      </main>
    );
  }

  const notes = fields.filter((f) => shown(state[f.name]?.valeur) && state[f.name]?.confiance !== "manquant");
  const patient = patientName(fields, state);
  const etat = status === "done"
    ? "Consultation terminée"
    : muted ? "Micro en pause"
    : discreet && !speaking ? `${ASSISTANTE} reste discrète`
    : speaking ? `${ASSISTANTE} parle` : `${ASSISTANTE} vous écoute`;
  const halo = Math.round(14 + level * 22);

  return (
    <main className="djm">
      <div className="head">
        <div style={{ minWidth: 0 }}>
          <p className="sub">Mode guidé · {titre}</p>
          <p className="strong">{patient ?? "Nouveau patient"}</p>
        </div>
        {status !== "done" && (
          <button type="button" className="round" aria-label="Terminer la consultation" onClick={stop}>
            <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
          </button>
        )}
      </div>

      <div className="stage">
        <div
          className={`orb ${speaking ? "parle" : ""}`}
          style={speaking ? undefined : { boxShadow: `0 0 0 ${halo}px #13615D, 0 0 0 ${halo + 14}px #11574F` }}
        >
          <Bars />
        </div>
        <p className="etat" aria-live="polite">{etat}</p>
        {status === "done" ? (
          <h1 className="question">{finalStatut === "termine" ? "Dossier enregistré." : finalStatut === "non_valide" ? "Dossier complet, mais non validé : à relire." : "Dossier incomplet, enregistré tel quel."}</h1>
        ) : (
          agentText && <h1 className="question">« {agentText} »</h1>
        )}
      </div>

      {error && <p className="erreur" role="alert">{error}</p>}

      {recap && status === "confirming" && (
        <div className="recap">
          <p style={{ fontWeight: 600, marginBottom: 4 }}>Récapitulatif</p>
          <p>{recap}</p>
          <p style={{ marginTop: 8, fontSize: 14 }}>Dites « c'est bon » pour valider, ou corrigez à la voix.</p>
        </div>
      )}

      {userText && status !== "done" && (
        <div className="bulle">
          <p className="sub">Vous{userLive ? " · en cours" : ""}</p>
          <p className="txt">{userText}</p>
        </div>
      )}

      {notes.length > 0 && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <p className="sub">Déjà noté · {notes.length} sur {fields.length}</p>
          <div className="chips">
            {notes.map((f) => (
              <span key={f.name} className={`chip ${state[f.name]?.confiance === "incertain" ? "doute" : ""}`}>
                {f.label} · {shown(state[f.name]?.valeur)}
              </span>
            ))}
          </div>
        </div>
      )}

      <div className="actions">
        {status === "done" ? (
          <button type="button" className="pill plein" style={{ flex: 1 }} onClick={() => setStatus("setup")}>
            Nouvelle consultation
          </button>
        ) : (
          <>
            <button type="button" className="pill" onClick={passer} disabled={!question}>Passer</button>
            <button type="button" className="micro" aria-pressed={muted} aria-label={muted ? "Reprendre l'écoute" : "Mettre l'écoute en pause"} onClick={toggleMute}>
              {muted ? (
                <svg width="26" height="26" viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5v14l11-7z" fill="currentColor" /></svg>
              ) : (
                <svg width="26" height="26" viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="5" width="4" height="14" rx="1.5" fill="currentColor" /><rect x="14" y="5" width="4" height="14" rx="1.5" fill="currentColor" /></svg>
              )}
            </button>
            <button type="button" className="pill plein" aria-pressed={discreet} onClick={() => sessionRef.current?.setDiscreet(!discreet)}>
              {discreet ? "Reprendre" : "Discret"}
            </button>
          </>
        )}
      </div>
    </main>
  );
}
