// UI-20.4 — Console de démo (design lab « Djeli »). Elle passe par l'API d'intégration publique
// (clé API → session → jeton éphémère → WebSocket), exactement comme une plateforme cliente.
// Console unique : /console y redirige (l'ancienne page de test a été retirée).
// UI-20.5 — Démo sans micro : un enregistrement peut être rejoué dans la session.
import { useEffect, useMemo, useRef, useState } from "react";
import { integrationApi, type SessionMode } from "../api/client";
import type { FieldDef } from "../api/types";
import { CONSENT_TEXT_FR, consentementOral } from "../consent";
import { startLive, type CoherenceAlert, type FormStateMap, type LiveSession, type TurnMetrics, type FieldSource } from "../live/liveClient";
import { decodeTo16k, streamPcm } from "../demo/replayFile";
import { AdminLink, Logo } from "../components/Brand";
import { useToast } from "../components/Toast";
import "../demo/demo.css";

/** Nom de l'assistante affiché pendant la démo (persona provisoire, voix en cours de création). */
const ASSISTANTE = "Awa";

const MODES: { id: SessionMode; label: string; aide: string }[] = [
  { id: "guide", label: "Guidé", aide: `${ASSISTANTE} converse avec vous et vous demande ce qui manque.` },
  { id: "ambiant", label: "Ambiant", aide: `${ASSISTANTE} écoute la consultation en silence et prend la parole au récapitulatif.` },
  { id: "dictee", label: "Dictée", aide: `Vous dictez ; ${ASSISTANTE} remplit le formulaire et ne pose que les questions utiles.` },
];
const KEY_STORAGE = "djeli-demo-key";

type Status = "setup" | "connecting" | "live" | "confirming" | "done";
interface Turn { who: "user" | "agent"; text: string; at: number }

const clock = (s: number) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
const shown = (v: unknown) => (v == null || v === "" ? null : Array.isArray(v) ? v.join(", ") : String(v));

function Bars() {
  const h = [8, 18, 26, 14, 22, 10];
  return (
    <svg width="56" height="28" viewBox="0 0 56 28" aria-hidden="true">
      {h.map((v, i) => <rect key={i} x={i * 9} y={(28 - v) / 2} width="4" height={v} rx="2" fill="#F6F1E8" />)}
    </svg>
  );
}

export function DemoPage() {
  const [apiKey, setApiKey] = useState(() => sessionStorage.getItem(KEY_STORAGE) ?? "");
  const [forms, setForms] = useState<{ form_id: string; titre: string }[]>([]);
  const [formId, setFormId] = useState("");
  const [status, setStatus] = useState<Status>("setup");
  const [error, setError] = useState<string | null>(null);
  const [titre, setTitre] = useState("");
  const [fields, setFields] = useState<FieldDef[]>([]);
  const [state, setState] = useState<FormStateMap>({});
  const [filledAt, setFilledAt] = useState<Record<string, number>>({});
  const [turns, setTurns] = useState<Turn[]>([]);
  const [partial, setPartial] = useState("");
  const [thinking, setThinking] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [level, setLevel] = useState(0);
  const [alerts, setAlerts] = useState<CoherenceAlert[]>([]);
  const [recap, setRecap] = useState<string | null>(null);
  const [discreet, setDiscreet] = useState(false);
  const [mode, setMode] = useState<SessionMode>("guide");
  // OPS-25.1 : en ambiant, le médecin lit le texte au patient et coche avant de démarrer.
  const [consentOk, setConsentOk] = useState(false);
  // OPS-25.2 : l'instance dit si elle accepte des données réelles (sinon : démo, fictives).
  const [donneesReelles, setDonneesReelles] = useState(false);
  const bloqueParConsentement = mode === "ambiant" && !consentOk;
  const [sources, setSources] = useState<Record<string, FieldSource>>({});
  const discreetRef = useRef(false);
  const [finalStatut, setFinalStatut] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [typed, setTyped] = useState("");
  const [replayProgress, setReplayProgress] = useState<number | null>(null);
  const [now, setNow] = useState(0);
  const [latences, setLatences] = useState<TurnMetrics[]>([]);
  // Détection de parole : côté serveur (Omni) ou dans le navigateur ; null = pas encore annoncée.
  const [serverVad, setServerVad] = useState<boolean | null>(null);
  const toast = useToast();

  const sessionRef = useRef<LiveSession | null>(null);
  const startRef = useRef(0);
  const cancelReplay = useRef(false);
  const chatEnd = useRef<HTMLDivElement | null>(null);
  const fileInput = useRef<HTMLInputElement | null>(null);

  const running = status === "live" || status === "confirming";
  const t = () => Math.floor((Date.now() - startRef.current) / 1000);

  useEffect(() => {
    if (!running) return;
    const id = setInterval(() => { setElapsed(t()); setNow(Date.now()); }, 500);
    return () => clearInterval(id);
  }, [running]);
  useEffect(() => { chatEnd.current?.scrollIntoView({ block: "nearest" }); }, [turns, partial, thinking]);
  // Pas de réponse de l'agent (phrase sans suite, panne) : l'indicateur ne reste pas affiché.
  useEffect(() => {
    if (!thinking) return;
    const id = setTimeout(() => setThinking(false), 8000);
    return () => clearTimeout(id);
  }, [thinking, turns]);
  useEffect(() => () => { cancelReplay.current = true; sessionRef.current?.stop(); }, []);

  const loadForms = async () => {
    setError(null);
    try {
      const f = await integrationApi.listForms(apiKey.trim());
      sessionStorage.setItem(KEY_STORAGE, apiKey.trim());
      integrationApi.hosting(apiKey.trim()).then((h) => setDonneesReelles(h.donnees === "reelles")).catch(() => setDonneesReelles(false));
      setForms(f);
      setFormId(f[0]?.form_id ?? "");
      if (f.length === 0) setError("Aucun formulaire publié pour cette clé.");
    } catch (e: any) {
      setError(e?.message ?? "Clé invalide ou API injoignable.");
    }
  };

  const onFormState = (s: FormStateMap) => {
    setState(s);
    setFilledAt((prev) => {
      const next = { ...prev };
      for (const [k, v] of Object.entries(s)) {
        if (shown(v?.valeur) && v.confiance !== "manquant" && !(k in next)) next[k] = Date.now();
      }
      return next;
    });
  };

  const start = async (microphone: boolean): Promise<LiveSession | null> => {
    setError(null);
    setStatus("connecting");
    setTurns([]); setPartial(""); setState({}); setFilledAt({}); setAlerts([]);
    setRecap(null); setFinalStatut(null); setLatences([]); setServerVad(null); setDiscreet(false); discreetRef.current = false; setSources({}); setThinking(false); setSpeaking(false); setElapsed(0);
    try {
      const info = await integrationApi.createSession(apiKey.trim(), formId, mode,
        mode === "ambiant" ? consentementOral() : undefined);
      if (mode === "ambiant") setConsentOk(false); // un patient = un consentement
      setTitre(info.form_schema.titre || formId);
      setFields(info.form_schema.fields || []);
      startRef.current = Date.now();
      const session = await startLive(
        info.ws_url,
        info.token,
        {
          onTranscript: (speaker, text, final) => {
            if (!text) return;
            if (speaker === "agent") {
              setThinking(false);
              setTurns((prev) => {
                const last = prev[prev.length - 1];
                if (last?.who === "agent") return [...prev.slice(0, -1), { ...last, text: `${last.text} ${text}` }];
                return [...prev, { who: "agent", text, at: t() }];
              });
            } else if (!final) {
              setPartial(text);
            } else {
              setPartial("");
              if (!discreetRef.current) setThinking(true);
              setTurns((prev) => [...prev, { who: "user", text, at: t() }]);
            }
          },
          onSessionConfig: (c) => setServerVad(c.serverVad),
          onReplay: (_champ, disponible) => {
            if (!disponible) toast("info", "Pas d'audio pour ce passage : il a été tapé au clavier ou n'est plus en mémoire.");
          },
          onFormState,
          onAwaitingConfirmation: (r) => { setStatus("confirming"); setRecap(r || "Récapitulatif prêt."); },
          onFinal: (statut, form) => {
            onFormState(form);
            setFinalStatut(statut);
            setStatus("done");
            setThinking(false);
          },
          onAlerts: (list, final) =>
            setAlerts((prev) => {
              if (final) return list;
              const vues = new Set(prev.map((a) => a.code + a.champs.join()));
              return [...prev, ...list.filter((a) => !vues.has(a.code + a.champs.join()))];
            }),
          onAgentSpeaking: (v) => { setSpeaking(v); if (v) setThinking(false); },
          onMicLevel: (l) => setLevel(l),
          onMetrics: (m) => setLatences((prev) => [...prev, m]),
          onFieldSource: (champs) => setSources((prev) => ({ ...prev, ...champs })),
          onDiscreet: (on) => { discreetRef.current = on; setDiscreet(on); if (on) setThinking(false); },
          onError: (m) => setError(m),
          onClose: () => setStatus("done"),
        },
        { microphone }
      );
      sessionRef.current = session;
      setStatus("live");
      return session;
    } catch (e: any) {
      setStatus("setup");
      setError(e?.message ?? "Démarrage impossible.");
      return null;
    }
  };

  const startWithFile = async (file: File) => {
    let pcm: Int16Array;
    try {
      pcm = await decodeTo16k(file);
    } catch {
      setError("Fichier audio illisible (WAV ou MP3 attendu).");
      return;
    }
    const session = sessionRef.current && running ? sessionRef.current : await start(false);
    if (!session) return;
    cancelReplay.current = false;
    const url = URL.createObjectURL(file);
    const player = new Audio(url); // le public entend l'enregistrement en même temps
    void player.play().catch(() => undefined);
    setReplayProgress(0);
    await streamPcm(pcm, session, (f) => { setReplayProgress(f); setLevel(0.25 + Math.random() * 0.5); }, () => cancelReplay.current);
    setReplayProgress(null);
    setLevel(0);
    URL.revokeObjectURL(url);
  };

  const stop = () => {
    cancelReplay.current = true;
    sessionRef.current?.stop();
    setStatus("done");
  };
  const say = () => {
    const v = typed.trim();
    if (!v) return;
    sessionRef.current?.sendText(v);
    setTyped("");
  };

  const required = useMemo(() => fields.filter((f) => f.required), [fields]);
  const filledCount = fields.filter((f) => shown(state[f.name]?.valeur) && state[f.name]?.confiance !== "manquant").length;
  const pct = fields.length ? Math.round((filledCount / fields.length) * 100) : 0;
  const openAlerts = alerts.filter((a) => a.statut === "a_verifier");

  const etat = !running
    ? finalStatut ? "Session terminée" : "Connexion…"
    : discreet && !speaking ? `${ASSISTANTE} reste discrète`
    : speaking ? `${ASSISTANTE} parle` : thinking ? `${ASSISTANTE} réfléchit…` : `${ASSISTANTE} vous écoute`;
  const etatLigne = status === "done"
    ? finalStatut === "termine" ? "Le dossier est validé. La plateforme peut le récupérer."
    : finalStatut === "non_valide" ? "Le dossier est complet, mais il n'a pas été validé : à relire." : "Le dossier est resté incomplet."
    : discreet
    ? "Parlez avec votre patient : je note en silence et je reprends au récapitulatif."
    : speaking
    ? "Parlez pour l'interrompre : elle se tait aussitôt."
    : status === "confirming"
      ? "Dites « c'est bon » pour valider, ou corrigez à la voix."
      : replayProgress !== null
        ? "Lecture de l'enregistrement de démonstration."
        : "Parlez naturellement. Le dossier se remplit pendant que vous parlez.";
  const halo = Math.round(8 + level * 26);

  if (status === "setup" || (status === "connecting" && turns.length === 0 && fields.length === 0)) {
    return (
      <div className="dj">
        <header className="dj-header">
          <span className="dj-brand"><Logo /> djeli</span>
          <span className="dj-pill dj-pill-neutral" style={{ marginLeft: "auto" }}>{donneesReelles ? "Instance de production" : "Démo · données fictives uniquement"}</span>
          <a className="dj-btn dj-btn-ghost" href="/docs">Documentation</a>
          <AdminLink />
        </header>
        <div className="dj-setup">
          <div className="dj-setup-card">
            <p className="dj-kicker" style={{ color: "#A8441F" }}>Voice AI clinique</p>
            <h1>Parlez à votre patient. {ASSISTANTE} écrit le dossier.</h1>
            <p className="dj-lead">
              Cette démo passe par l'API publique, comme une plateforme de santé intégrée : clé API, session, puis flux audio en temps réel.
            </p>
            <div>
              <label className="dj-label" htmlFor="dj-key">Clé API de la plateforme</label>
              <div className="dj-row">
                <input id="dj-key" className="dj-input grow" type="password" autoComplete="off" value={apiKey} onChange={(e) => setApiKey(e.target.value)} placeholder="X-API-Key" />
                <button type="button" className="dj-btn dj-btn-ghost" onClick={loadForms} disabled={!apiKey.trim()}>Charger</button>
              </div>
            </div>
            {forms.length > 0 && (
              <div>
                <label className="dj-label" htmlFor="dj-form">Formulaire</label>
                <select id="dj-form" className="dj-select" value={formId} onChange={(e) => setFormId(e.target.value)}>
                  {forms.map((f) => <option key={f.form_id} value={f.form_id}>{f.titre}</option>)}
                </select>
              </div>
            )}
            {forms.length > 0 && (
              <fieldset style={{ border: 0, padding: 0, margin: 0 }}>
                <legend className="dj-label">Mode</legend>
                <div className="dj-row" role="radiogroup">
                  {MODES.map((m) => (
                    <button key={m.id} type="button" role="radio" aria-checked={mode === m.id}
                      className={`dj-btn ${mode === m.id ? "dj-btn-dark" : "dj-btn-ghost"}`}
                      title={m.aide} onClick={() => setMode(m.id)}>
                      {m.label}
                    </button>
                  ))}
                </div>
                <p className="dj-note">{MODES.find((m) => m.id === mode)?.aide}</p>
              </fieldset>
            )}
            {forms.length > 0 && mode === "ambiant" && (
              <div className="dj-consent" role="group" aria-labelledby="dj-consent-titre">
                <p id="dj-consent-titre" className="dj-label">À lire au patient avant de commencer</p>
                <p className="dj-consent-texte">{CONSENT_TEXT_FR}</p>
                <label className="dj-consent-case">
                  <input type="checkbox" checked={consentOk} onChange={(e) => setConsentOk(e.target.checked)} />
                  Le patient a été informé et accepte (consentement oral, tracé sans son identité).
                </label>
              </div>
            )}
            <div className="dj-row">
              <button type="button" className="dj-btn dj-btn-primary" onClick={() => void start(true)} disabled={!formId || status === "connecting" || bloqueParConsentement}>
                {status === "connecting" ? "Connexion…" : "Démarrer avec le micro"}
              </button>
              <button type="button" className="dj-btn dj-btn-ghost" onClick={() => fileInput.current?.click()} disabled={!formId || status === "connecting" || bloqueParConsentement}>
                Rejouer un enregistrement
              </button>
              <input ref={fileInput} type="file" accept="audio/*" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void startWithFile(f); }} />
            </div>
            {error && <p role="alert" className="dj-note" style={{ color: "var(--laterite-texte)" }}>{error}</p>}
            <p className="dj-note">Utilisez un casque ou des haut-parleurs avec annulation d'écho. Aucune donnée de santé réelle : l'instance de démonstration n'est pas hébergée en Afrique de l'Ouest.</p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="dj">
      <header className="dj-header">
        <span className="dj-brand"><Logo /> djeli</span>
        <div>
          <p style={{ fontWeight: 600 }}>{titre}</p>
          <p style={{ fontSize: 13, color: "var(--doux)" }}>{donneesReelles ? "Consultation" : "Patient fictif · démonstration"}</p>
        </div>
        {running ? (
          <span className="dj-pill dj-pill-rec"><span className="dot" />En direct · {clock(elapsed)}</span>
        ) : (
          <span className="dj-pill dj-pill-ok">{finalStatut === "termine" ? "Dossier validé" : finalStatut === "non_valide" ? "Dossier à relire" : `Session terminée${finalStatut ? ` (${finalStatut})` : ""}`}</span>
        )}
        <div className="dj-row" style={{ marginLeft: "auto" }}>
          {running ? (
            <>
              <button type="button" className="dj-btn dj-btn-ghost" onClick={() => fileInput.current?.click()} disabled={replayProgress !== null}>Rejouer un enregistrement</button>
              <button type="button" className="dj-btn dj-btn-ghost" aria-pressed={discreet} onClick={() => sessionRef.current?.setDiscreet(!discreet)} title="L'assistante se tait pendant que vous parlez au patient">
                {discreet ? "Reprendre la parole" : "Mode discret"}
              </button>
              {serverVad === false && (
                <button type="button" className="dj-btn dj-btn-ghost" onClick={() => sessionRef.current?.endTurn()}>J'ai fini de parler</button>
              )}
              <button type="button" className="dj-btn dj-btn-dark" onClick={stop}>Terminer</button>
            </>
          ) : (
            <>
              <AdminLink />
              <button type="button" className="dj-btn dj-btn-primary" onClick={() => setStatus("setup")}>Nouvelle session</button>
            </>
          )}
          <input ref={fileInput} type="file" accept="audio/*" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void startWithFile(f); }} />
        </div>
      </header>

      <main className="dj-main">
        <section aria-label="Conversation" className="dj-panel dj-col-chat">
          <div className="dj-panel-head"><h2>Conversation</h2><span style={{ fontSize: 12, color: "var(--doux)" }}>{turns.length} échange(s)</span></div>
          <div className="dj-chat" aria-live="polite">
            {turns.length === 0 && !partial && <p style={{ color: "var(--doux)" }}>{ASSISTANTE} va vous saluer…</p>}
            {turns.map((x, i) => (
              <div key={i} className={`dj-turn ${x.who}`}>
                <p className="who">{x.who === "user" ? "Docteur" : ASSISTANTE} · {clock(x.at)}</p>
                <p>{x.text}</p>
              </div>
            ))}
            {partial && (
              <div className="dj-turn user" style={{ opacity: 0.7 }}>
                <p className="who">Docteur · en cours</p>
                <p>{partial}…</p>
              </div>
            )}
            {thinking && running && (
              <div className="dj-turn agent"><p className="who">{ASSISTANTE}</p><span className="dj-typing" aria-label="réfléchit"><span /><span /><span /></span></div>
            )}
            <div ref={chatEnd} />
          </div>
          {running && (
            <div className="dj-composer">
              <label htmlFor="dj-typed" className="sr-only" style={{ position: "absolute", left: -9999 }}>Écrire au lieu de parler</label>
              <input id="dj-typed" className="dj-input" placeholder="Écrire au lieu de parler…" value={typed} onChange={(e) => setTyped(e.target.value)} onKeyDown={(e) => e.key === "Enter" && say()} />
              <button type="button" className="dj-btn dj-btn-ghost" onClick={say} disabled={!typed.trim()}>Envoyer</button>
            </div>
          )}
        </section>

        <section aria-label="Formulaire" className="dj-panel dj-col-form" style={{ padding: 24, gap: 18 }}>
          <div className="dj-panel-head" style={{ alignItems: "flex-end" }}>
            <div>
              <h1 style={{ fontSize: 28 }}>{titre}</h1>
              <p style={{ fontSize: 14, color: "var(--doux)" }}>
                {filledCount} champ(s) sur {fields.length} · {required.length} obligatoire(s)
                {running && " · ▶ réécoute la phrase d'où vient la valeur"}
              </p>
            </div>
            <div className="dj-progress" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="Avancement du dossier"><span style={{ width: `${pct}%` }} /></div>
          </div>
          <div className="dj-fields">
            {fields.map((f) => {
              const v = state[f.name];
              const val = shown(v?.valeur);
              const conf = v?.confiance ?? "manquant";
              const fresh = filledAt[f.name] && now - filledAt[f.name] < 4000;
              const alerte = openAlerts.some((a) => a.champs.includes(f.name));
              const cls = !val || conf === "manquant" ? "empty" : alerte ? "unsure" : conf === "incertain" ? "unsure" : fresh ? "fresh" : "";
              return (
                <div key={f.name} className={`dj-field ${cls}`}>
                  <div style={{ minWidth: 0 }}>
                    <p className="lbl">
                      {f.label}{f.required ? " *" : ""}
                      {fresh && val ? " · à l'instant" : conf === "incertain" && val ? " · à confirmer" : ""}
                    </p>
                    <p className="val">{val ?? "En attente"}</p>
                    {val && sources[f.name] && (
                      <p className="dj-note" style={{ fontStyle: "italic", marginTop: 2 }} title="Phrase d'où vient la valeur">« {sources[f.name].phrase} »</p>
                    )}
                  </div>
                  {running && val && conf !== "manquant" && (
                    <button type="button" className="dj-play" aria-label={`Réécouter la phrase source de ${f.label}`} onClick={() => sessionRef.current?.requestReplay(f.name)}>
                      ▶ {sources[f.name]?.t != null ? clock(Math.floor(sources[f.name].t as number)) : filledAt[f.name] ? clock(Math.max(0, Math.floor((filledAt[f.name] - startRef.current) / 1000))) : ""}
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        </section>

        <aside aria-label="Assistante" className="dj-col-side">
          <div className="dj-orb-card">
            <div
              className={`dj-orb ${speaking ? "speaking" : ""}`}
              style={{ boxShadow: `0 0 0 ${halo}px #13615D, 0 0 0 ${halo * 2}px #11574F` }}
            >
              <Bars />
            </div>
            <h2 style={{ fontSize: 22 }} aria-live="polite">{etat}</h2>
            <p>{etatLigne}</p>
            {running && serverVad !== null && (
              <p style={{ fontSize: 12 }}>{serverVad ? "Pauses détectées par le serveur (Silero)." : "Pauses détectées par le navigateur, après environ 1 s de silence."}</p>
            )}
            {replayProgress !== null && (
              <div className="dj-progress" style={{ width: "100%", background: "#13615D" }}><span style={{ width: `${Math.round(replayProgress * 100)}%`, background: "#E07A4F" }} /></div>
            )}
          </div>

          {latences.length > 0 && (() => {
            const derniere = latences[latences.length - 1];
            const totaux = latences.map((m) => m.total_ms).filter((v): v is number => v != null).sort((a, b) => a - b);
            const mediane = totaux.length ? totaux[Math.floor(totaux.length / 2)] : null;
            const etape = (label: string, v: number | null) => (v == null ? null : <span>{label} {v} ms</span>);
            return (
              <div className="dj-panel" style={{ padding: 16, gap: 6 }}>
                <p className="dj-kicker">Latence de réponse</p>
                <p style={{ fontFamily: "var(--police-titre)", fontSize: 28, fontWeight: 700 }}>
                  {derniere.total_ms ?? "—"} ms
                  {mediane != null && totaux.length > 1 && <span style={{ fontSize: 14, fontWeight: 500, color: "var(--doux)" }}> · médiane {mediane} ms sur {totaux.length} tours</span>}
                </p>
                <p className="dj-note" style={{ display: "flex", flexWrap: "wrap", gap: "4px 12px" }}>
                  {etape("écoute", derniere.endpoint_to_transcript_ms)}
                  {etape("réflexion", derniere.transcript_to_agent_text_ms)}
                  {etape("voix", derniere.agent_text_to_audio_ms)}
                </p>
              </div>
            );
          })()}

          {alerts.map((a) => (
            <div key={a.code + a.champs.join()} role="alert" className="dj-alert">
              <p className="dj-kicker kicker">Alerte de cohérence · {a.statut === "a_verifier" ? "à vérifier" : a.statut === "confirmee" ? "confirmée" : "corrigée"}</p>
              <p className="msg">{a.message}</p>
              {a.reference === "brouillon" && <p className="dj-note">Table de référence en attente de validation médicale.</p>}
            </div>
          ))}

          {recap && (
            <div className="dj-recap">
              <p className="dj-kicker" style={{ color: "var(--lagune)" }}>Récap vocal</p>
              <p style={{ fontSize: 15, lineHeight: 1.5 }}>{recap}</p>
              {status === "confirming" && <p className="dj-note">Validation d'un simple « c'est bon ».</p>}
            </div>
          )}

          {error && <p role="alert" className="dj-note" style={{ color: "var(--laterite-texte)" }}>{error}</p>}
        </aside>
      </main>
    </div>
  );
}
