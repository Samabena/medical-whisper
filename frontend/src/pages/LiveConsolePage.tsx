import { useMemo, useRef, useState } from "react";
import { integrationApi } from "../api/client";
import type { FieldDef } from "../api/types";
import { startLive, type CoherenceAlert, type FormStateMap, type LiveSession } from "../live/liveClient";

const ALERT_STATUT: Record<CoherenceAlert["statut"], { label: string; tone: "warning" | "success" | "neutral" }> = {
  a_verifier: { label: "À vérifier", tone: "warning" },
  confirmee: { label: "Confirmée", tone: "neutral" },
  corrigee: { label: "Corrigée", tone: "success" },
};
import { Badge, Button, Card, CardHeader, EmptyState, Field, PageHeader } from "../components/ui";
import { IconConsole, IconPlay, IconSkip, IconStop } from "../components/Icons";
import { useToast } from "../components/Toast";

type Status = "idle" | "connecting" | "live" | "confirming" | "done";

const STATUS_LABEL: Record<Status, string> = {
  idle: "En attente", connecting: "Connexion…", live: "En direct",
  confirming: "À confirmer", done: "Terminé",
};

export function LiveConsolePage() {
  const [apiKey, setApiKey] = useState("");
  const [forms, setForms] = useState<{ form_id: string; titre: string }[]>([]);
  const [formId, setFormId] = useState("");
  const [status, setStatus] = useState<Status>("idle");
  const [transcript, setTranscript] = useState<{ who: string; text: string }[]>([]);
  const [state, setState] = useState<FormStateMap>({});
  const [fields, setFields] = useState<FieldDef[]>([]);
  const [utterance, setUtterance] = useState("");
  const [alerts, setAlerts] = useState<CoherenceAlert[]>([]);
  const [serverVad, setServerVad] = useState<boolean | null>(null);
  const sessionRef = useRef<LiveSession | null>(null);
  const toast = useToast();

  const loadForms = async () => {
    try {
      const f = await integrationApi.listForms(apiKey);
      setForms(f);
      if (f[0]) setFormId(f[0].form_id);
      if (f.length === 0) toast("info", "Aucun formulaire publié pour cette clé.");
    } catch (e: any) {
      toast("error", e?.message ?? "Clé invalide ou API injoignable.");
    }
  };

  const start = async () => {
    setStatus("connecting");
    setTranscript([]);
    setState({});
    setAlerts([]);
    setServerVad(null);
    try {
      const session = await integrationApi.createSession(apiKey, formId);
      setFields(session.form_schema.fields || []);
      sessionRef.current = await startLive(session.ws_url, session.token, {
        onSessionConfig: ({ serverVad }) => setServerVad(serverVad),
        onTranscript: (who, text) => text && setTranscript((t) => [...t, { who, text }]),
        onFormState: (s) => setState(s),
        onAwaitingConfirmation: () => {
          setStatus("confirming");
          toast("info", "Formulaire complet : confirmez (« oui c'est bon ») ou corrigez à la voix.");
        },
        onFinal: (statut, form) => {
          setState(form);
          setStatus("done");
          toast(statut === "termine" ? "success" : "info", `Session terminée (${statut}).`);
        },
        onAlerts: (list, final) =>
          setAlerts((prev) => {
            if (final) return list; // statuts définitifs : confirmee / corrigee
            const vues = new Set(prev.map((a) => a.code + a.champs.join()));
            return [...prev, ...list.filter((a) => !vues.has(a.code + a.champs.join()))];
          }),
        onReplay: (_champ, available) => {
          if (!available) toast("info", "Pas d'audio pour ce passage (saisi au clavier ou plus en mémoire).");
        },
        onError: (m) => toast("error", m),
        onClose: () => setStatus((s) => (s === "done" ? s : "idle")),
      });
      setStatus("live");
    } catch (e: any) {
      setStatus("idle");
      toast("error", e?.message ?? "Démarrage impossible.");
    }
  };

  const endTurn = () => sessionRef.current?.endTurn();
  const say = () => {
    const t = utterance.trim();
    if (!t) return;
    sessionRef.current?.sendText(t);
    setUtterance("");
  };
  const stop = () => {
    sessionRef.current?.stop();
    setStatus("done");
  };

  const running = status === "live" || status === "confirming";
  const required = useMemo(() => fields.filter((f) => f.required), [fields]);
  const filled = required.filter((f) => state[f.name]?.confiance === "confiant").length;
  const pct = required.length ? Math.round((filled / required.length) * 100) : 0;

  return (
    <div>
      <PageHeader
        title="Console de test live"
        sub="Simulez une intégration cliente : la clé API d'un compte pilote un vrai dialogue vocal."
        actions={
          <span className={`status-pill ${status}`}>
            <span className="status-dot" /> {STATUS_LABEL[status]}
          </span>
        }
      />

      <Card>
        <div className="card-body">
          <div className="session-bar">
            <input className="input flex-1" placeholder="Clé API du compte (X-API-Key)" value={apiKey} onChange={(e) => setApiKey(e.target.value)} disabled={running} />
            <Button variant="secondary" onClick={loadForms} disabled={!apiKey || running}>Charger</Button>
            <select className="select" value={formId} onChange={(e) => setFormId(e.target.value)} disabled={running || forms.length === 0} style={{ minWidth: 180 }}>
              {forms.length === 0 ? <option value="">— formulaires —</option> : forms.map((f) => <option key={f.form_id} value={f.form_id}>{f.titre}</option>)}
            </select>
            {!running ? (
              <Button variant="primary" onClick={start} disabled={!formId}><IconPlay size={16} /> Démarrer</Button>
            ) : (
              <>
                <Button variant="secondary" onClick={endTurn}><IconSkip size={16} /> Fin de tour</Button>
                <Button variant="danger" onClick={stop}><IconStop size={16} /> Arrêter</Button>
              </>
            )}
          </div>
          <p className="subtle mt-2">
            Mode démo texte : la reconnaissance vocale réelle passe par le serveur STT en ligne de l'équipe.
            Ici, <strong>tape ce que dirait le médecin</strong> dans le champ de conversation pour remplir le formulaire.
          </p>
          {serverVad !== null && (
            <p className="subtle mt-2">
              {serverVad
                ? "Écoute : détection de parole côté serveur (Silero). Le micro est transmis en continu ; le texte de chaque phrase s'affiche une fois la phrase terminée."
                : "Écoute : détection de parole dans le navigateur, fin de tour après environ 1 s de silence."}
            </p>
          )}
        </div>
      </Card>

      {status === "idle" && transcript.length === 0 ? (
        <Card>
          <EmptyState
            icon={<IconConsole size={24} />}
            title="Prêt à tester"
            sub="Collez une clé API, chargez les formulaires publiés, puis démarrez une session. Autorisez le micro pour parler à l'agent."
          />
        </Card>
      ) : (
        <div className="console-grid">
          <Card>
            <CardHeader title="Conversation" sub="Transcript temps réel (agent ↔ utilisateur)." />
            <div className="card-body">
              {transcript.length === 0 ? (
                <p className="muted">En attente du premier échange…</p>
              ) : (
                <div className="chat">
                  {transcript.map((t, i) => (
                    <div key={i} className={`bubble ${t.who === "user" ? "user" : "agent"}`}>
                      <div className="who">{t.who === "user" ? "Vous" : "Agent"}</div>
                      {t.text}
                    </div>
                  ))}
                </div>
              )}

              {running && (
                <div className="row mt-4" style={{ borderTop: "1px solid var(--border)", paddingTop: 14 }}>
                  <input
                    className="input flex-1"
                    placeholder="Ex. nom: Dupont, diagnostic: migraine"
                    value={utterance}
                    onChange={(e) => setUtterance(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && say()}
                  />
                  <Button variant="primary" onClick={say} disabled={!utterance.trim()}>Envoyer</Button>
                </div>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader title="Formulaire" sub={`${filled}/${required.length} champ(s) requis`} />
            <div className="card-body">
              <div className="progress" style={{ marginBottom: 14 }}><span style={{ width: `${pct}%` }} /></div>
              <div className="field-list">
                {fields.map((f) => {
                  const v = state[f.name];
                  const conf = v?.confiance ?? "manquant";
                  const tone = conf === "confiant" ? "success" : conf === "incertain" ? "warning" : "neutral";
                  return (
                    <div className="field-item" key={f.name}>
                      <div className="field-meta">
                        <div className="field-name">{f.label} {f.required && <span style={{ color: "var(--danger)" }}>*</span>}</div>
                        <div className="field-val">{v?.valeur != null && v.valeur !== "" ? String(v.valeur) : "—"}</div>
                      </div>
                      <span className="row" style={{ gap: 6 }}>
                        {running && v?.valeur != null && conf !== "manquant" && (
                          <Button
                            variant="secondary"
                            className="btn-sm"
                            title="Réécouter le passage d'où vient cette valeur"
                            onClick={() => sessionRef.current?.requestReplay(f.name)}
                          >
                            <IconPlay size={13} /> Réécouter
                          </Button>
                        )}
                        <Badge tone={tone as any} dot>{conf}</Badge>
                      </span>
                    </div>
                  );
                })}
              </div>
              {alerts.length > 0 && (
                <div className="mt-4" style={{ borderTop: "1px solid var(--border)", paddingTop: 14 }}>
                  <div className="field-name" style={{ marginBottom: 8 }}>Alertes de cohérence</div>
                  {alerts.map((a) => (
                    <div className="field-item" key={a.code + a.champs.join()}>
                      <div className="field-meta">
                        <div className="field-val">{a.severite === "critique" ? "⚠ " : ""}{a.message}</div>
                        <div className="subtle">
                          {a.champs.join(", ")}
                          {a.reference === "brouillon" && " · table de référence non encore validée"}
                        </div>
                      </div>
                      <Badge tone={ALERT_STATUT[a.statut].tone} dot>
                        {ALERT_STATUT[a.statut].label}
                      </Badge>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}
