// API-24.4 — Widget intégrable <djeli-session>, au-dessus du client live de la console.
//
// Intégration en une ligne dans une page tierce :
//   <script type="module" src="https://VOTRE-DJELI/widget/djeli-session.js"></script><djeli-session session-url="/api/djeli-session" mode="guide" voice="awa"></djeli-session>
//
// `session-url` est un endpoint de VOTRE backend : il reçoit `{mode, voice}` en POST, crée la
// session avec votre clé API (POST /v1/integration/sessions) et renvoie la réponse telle quelle
// ({ws_url, token, form_schema, …}). La clé API ne touche donc jamais le navigateur.
// Variante sans endpoint : attributs `ws-url` et `token` (jeton éphémère déjà obtenu).
//
// Événements émis (CustomEvent, remontent hors du shadow DOM) :
//   djeli-ready {session_id}, djeli-form-state {form}, djeli-awaiting-confirmation {recap},
//   djeli-final {statut, form}, djeli-error {message}, djeli-end.
// Méthodes : start(), stop(). Rien n'est stocké dans le navigateur.
//
// OPS-25.1 — mode="ambiant" : la voix du patient est captée. Le widget affiche le texte
// d'information à lire au patient et n'ouvre la session qu'après « Le patient accepte » ;
// il envoie alors `patient_consent: {method: "oral", obtained_at}` à session-url, que votre
// backend transmet tel quel. Consentement déjà recueilli chez vous : attribut
// consent-method="ecrit" ou "plateforme" (pas d'écran). Refus : événement djeli-consent-refused.
import { CONSENT_TEXT_FR, CONSENT_VERSION, consentementOral, type PatientConsent } from "../consent";
import { startLive, type FormStateMap, type LiveSession } from "../live/liveClient";

type Etat = "pret" | "consentement" | "refus" | "connexion" | "ecoute" | "parle" | "discret" | "recap" | "fini" | "erreur";
interface Champ { name: string; label: string }

const STYLE = `
:host { all: initial; display: block; text-align: left; line-height: 1.4; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; color: #14201e; }
.carte { background: #fffdf8; border: 1px solid #e3d8c4; border-radius: 20px; padding: 18px; display: flex; flex-direction: column; gap: 12px; max-width: 460px; box-sizing: border-box; }
.tete { display: flex; align-items: center; gap: 12px; }
.orbe { flex: none; width: 48px; height: 48px; border-radius: 50%; background: #0e4f4c; display: flex; align-items: center; justify-content: center; transition: box-shadow .12s linear; }
.orbe.parle { animation: pouls 1.2s ease-in-out infinite; }
@keyframes pouls { 50% { box-shadow: 0 0 0 10px rgba(19,113,107,.25); } }
.etat { font-weight: 600; font-size: 15px; }
.sous { font-size: 13px; color: #5a625f; }
.phrase { font-size: 16px; line-height: 1.45; margin: 0; }
.puces { display: flex; flex-wrap: wrap; gap: 6px; }
.puce { font-size: 13px; padding: 4px 10px; border-radius: 999px; background: #e4f1ee; color: #0e4f4c; }
.puce.doute { background: #fdf3ee; color: #7a3518; }
.consent { border: 1px solid #e3d8c4; background: #fff; border-radius: 14px; padding: 12px; font-size: 14px; line-height: 1.5; }
.consent p { margin: 0 0 6px; }
.recap { border: 1.5px solid #0e4f4c; background: #e4f1ee; border-radius: 14px; padding: 12px; font-size: 14px; line-height: 1.45; }
.erreur { border: 1.5px solid #c0502a; background: #fdf3ee; color: #7a3518; border-radius: 14px; padding: 10px 12px; font-size: 14px; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; }
button { font: inherit; font-weight: 600; font-size: 14px; min-height: 40px; padding: 0 16px; border-radius: 999px; border: 1px solid #cfc4b0; background: transparent; color: #14201e; cursor: pointer; }
button.plein { background: #0e4f4c; color: #f6f1e8; border-color: #0e4f4c; }
button:disabled { opacity: .55; cursor: not-allowed; }
button:focus-visible { outline: 3px solid #13716b; outline-offset: 2px; }
@media (prefers-reduced-motion: reduce) { .orbe.parle { animation: none; } }
`;

const LIBELLES: Record<Etat, string> = {
  pret: "Prêt", consentement: "Informez le patient", refus: "Consultation sans l'assistant", connexion: "Connexion…", ecoute: "Awa vous écoute", parle: "Awa parle",
  discret: "Awa reste discrète", recap: "Récapitulatif : validez à la voix", fini: "Dossier transmis",
  erreur: "Session interrompue",
};

const afficher = (v: unknown) => (v == null || v === "" ? "" : Array.isArray(v) ? v.join(", ") : String(v));

export class DjeliSessionElement extends HTMLElement {
  static get observedAttributes() { return ["session-url", "ws-url", "token", "mode", "voice", "consent-method"]; }

  private racine: ShadowRoot;
  private live: LiveSession | null = null;
  private etat: Etat = "pret";
  private champs: Champ[] = [];
  private formulaire: FormStateMap = {};
  private phrase = "";
  private recap = "";
  private erreur = "";
  private discret = false;
  private finAgent = true;
  private consentement: PatientConsent | null = null;
  private demo = false; // OPS-25.2 : instance en données fictives

  constructor() {
    super();
    this.racine = this.attachShadow({ mode: "open" });
  }

  connectedCallback() { this.rendre(); }
  disconnectedCallback() { this.stop(); }

  /** Démarre la session (à appeler depuis un geste de l'utilisateur : le micro l'exige). */
  async start(): Promise<void> {
    if (this.live || this.etat === "connexion") return;
    if (this.consentementAttendu()) return this.poser("consentement");
    this.erreur = ""; this.recap = ""; this.phrase = ""; this.formulaire = {};
    this.poser("connexion");
    try {
      const { wsUrl, token, sessionId } = await this.obtenirJeton();
      this.live = await startLive(wsUrl, token, {
        onTranscript: (qui, texte) => {
          if (qui !== "agent" || !texte) return;
          this.phrase = this.finAgent ? texte : `${this.phrase} ${texte}`;
          this.finAgent = false;
          this.rendre();
        },
        onAgentSpeaking: (oui) => {
          if (!oui) this.finAgent = true;
          if (this.etat === "recap" || this.etat === "fini") return this.rendre();
          this.poser(oui ? "parle" : this.discret ? "discret" : "ecoute");
        },
        onDiscreet: (on) => { this.discret = on; if (this.etat === "ecoute" || this.etat === "discret") this.poser(on ? "discret" : "ecoute"); },
        onFormState: (f) => { this.formulaire = f; this.emettre("djeli-form-state", { form: f }); this.rendre(); },
        onAwaitingConfirmation: (r) => { this.recap = r; this.erreur = ""; this.poser("recap"); this.emettre("djeli-awaiting-confirmation", { recap: r }); },
        onFinal: (statut, form) => {
          this.formulaire = form;
          this.erreur = "";
          this.poser("fini");
          this.emettre("djeli-final", { statut, form });
        },
        // Sans micro ou sans connexion, la session vocale n'a plus de sens : on l'arrête.
        // Les autres erreurs (passagères, côté serveur) sont affichées sans couper.
        onError: (m) => (/^Micro|WebSocket/.test(m) ? this.echec(m) : this.signaler(m)),
        onClose: () => {
          this.live = null;
          // Toujours redessiner : les boutons de session en cours laissent place à « Nouvelle session ».
          this.poser(this.etat === "fini" || this.etat === "erreur" ? this.etat : "pret");
          this.emettre("djeli-end", {});
        },
      });
      this.poser("ecoute");
      this.emettre("djeli-ready", { session_id: sessionId });
    } catch (e) {
      this.echec(e instanceof Error ? e.message : "Démarrage impossible.");
    }
  }

  /** OPS-25.1 : mode ambiant sans jeton ni consentement déjà recueilli → écran d'information. */
  private consentementAttendu(): boolean {
    if (this.getAttribute("mode") !== "ambiant" || this.getAttribute("ws-url")) return false;
    const methode = this.getAttribute("consent-method");
    if (methode === "ecrit" || methode === "plateforme") {
      this.consentement = { method: methode, obtained_at: new Date().toISOString() };
      return false;
    }
    if (this.etat === "consentement" && this.consentement) return false;
    this.consentement = null;
    return true;
  }

  private accepter() {
    this.consentement = consentementOral();
    this.emettre("djeli-consent", { method: "oral", version: CONSENT_VERSION });
    void this.start();
  }

  private refuser() {
    this.consentement = null;
    this.poser("refus");
    this.emettre("djeli-consent-refused", { version: CONSENT_VERSION });
  }

  stop(): void {
    this.live?.stop();
    this.live = null;
    if (this.isConnected) this.rendre();
  }

  private async obtenirJeton(): Promise<{ wsUrl: string; token: string; sessionId: string | null }> {
    const direct = this.getAttribute("ws-url");
    const jeton = this.getAttribute("token");
    if (direct && jeton) return { wsUrl: direct, token: jeton, sessionId: null };
    const url = this.getAttribute("session-url");
    if (!url) throw new Error("Attribut session-url (ou ws-url + token) manquant.");
    const corps: Record<string, unknown> = {};
    for (const a of ["mode", "voice"]) { const v = this.getAttribute(a); if (v) corps[a] = v; }
    if (this.consentement) corps.patient_consent = this.consentement;
    const r = await fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps),
    });
    if (!r.ok) throw new Error(`Création de la session refusée (${r.status}).`);
    const s = await r.json();
    if (!s?.ws_url || !s?.token) throw new Error("Réponse de session-url sans ws_url ni token.");
    this.demo = s.donnees === "fictives";
    const fields = s.form_schema?.fields;
    this.champs = Array.isArray(fields) ? fields.map((f: Champ) => ({ name: f.name, label: f.label || f.name })) : [];
    return { wsUrl: s.ws_url, token: s.token, sessionId: s.session_id ?? null };
  }

  private signaler(message: string) {
    this.erreur = message;
    this.rendre();
    this.emettre("djeli-error", { message });
  }

  private echec(message: string) {
    this.erreur = message;
    this.stop();
    this.poser("erreur");
    this.emettre("djeli-error", { message });
  }

  private emettre(nom: string, detail: unknown) {
    this.dispatchEvent(new CustomEvent(nom, { detail, bubbles: true, composed: true }));
  }

  private poser(e: Etat) { this.etat = e; this.rendre(); }

  private rendre() {
    const enCours = this.live !== null;
    const libelle = (n: string) => this.champs.find((c) => c.name === n)?.label ?? n;
    const notes = Object.entries(this.formulaire).filter(([, v]) => afficher(v?.valeur) && v?.confiance !== "manquant");
    const r = this.racine;
    r.innerHTML = "";
    const style = document.createElement("style");
    style.textContent = STYLE;
    const carte = el("section", "carte");
    carte.setAttribute("aria-label", "Assistante vocale Djeli");

    const tete = el("div", "tete");
    const orbe = el("div", `orbe${this.etat === "parle" ? " parle" : ""}`);
    orbe.setAttribute("aria-hidden", "true");
    const bloc = el("div");
    const etat = el("div", "etat", LIBELLES[this.etat]);
    etat.setAttribute("aria-live", "polite");
    bloc.append(etat, el("div", "sous", notes.length ? `${notes.length} champ(s) noté(s)` : "Remplissage du dossier à la voix"));
    tete.append(orbe, bloc);
    carte.append(tete);
    if (this.demo) carte.append(el("div", "sous", "Démonstration : données fictives uniquement, aucun vrai patient."));

    if (this.phrase && this.etat !== "fini") carte.append(el("p", "phrase", `« ${this.phrase} »`));
    if (this.etat === "recap" && this.recap) carte.append(el("div", "recap", this.recap));
    if (this.etat === "consentement") {
      const c = el("div", "consent");
      c.append(el("p", "", "À lire au patient avant de commencer :"), el("p", "", CONSENT_TEXT_FR));
      carte.append(c);
    }
    if (this.etat === "refus") carte.append(el("p", "sous", "Le patient a refusé : rien n'a été écouté. Remplissez le dossier comme d'habitude."));
    if (this.erreur) { const e = el("div", "erreur", this.erreur); e.setAttribute("role", "alert"); carte.append(e); }
    if (notes.length) {
      const puces = el("div", "puces");
      for (const [nom, v] of notes) puces.append(el("span", `puce${v.confiance === "incertain" ? " doute" : ""}`, `${libelle(nom)} · ${afficher(v.valeur)}`));
      carte.append(puces);
    }

    const actions = el("div", "actions");
    if (!enCours && this.etat === "consentement") {
      actions.append(
        bouton("Le patient accepte", "plein", () => this.accepter()),
        bouton("Le patient refuse", "", () => this.refuser()),
      );
    } else if (!enCours) {
      const go = bouton(this.etat === "fini" ? "Nouvelle session" : "Démarrer", "plein", () => void this.start());
      go.disabled = this.etat === "connexion";
      actions.append(go);
    } else {
      actions.append(
        bouton(this.discret ? "Reprendre la parole" : "Mode discret", "", () => this.live?.setDiscreet(!this.discret)),
        bouton("Terminer", "", () => this.stop()),
      );
    }
    carte.append(actions);
    r.append(style, carte);
  }
}

function el(tag: string, classe = "", texte?: string): HTMLElement {
  const n = document.createElement(tag);
  if (classe) n.className = classe;
  if (texte != null) n.textContent = texte; // jamais innerHTML avec du contenu : pas d'injection
  return n;
}

function bouton(texte: string, classe: string, clic: () => void): HTMLButtonElement {
  const b = el("button", classe, texte) as HTMLButtonElement;
  b.type = "button";
  b.addEventListener("click", clic);
  return b;
}

if (!customElements.get("djeli-session")) customElements.define("djeli-session", DjeliSessionElement);
