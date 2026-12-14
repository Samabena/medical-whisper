// SDK serveur (Node) pour Voice-to-Form Live (INT-5.3).
// À utiliser depuis VOTRE backend : la clé API ne doit jamais atteindre le navigateur.

export type SessionMode = "guide" | "ambiant" | "dictee";

export interface Voice {
  id: string;
  label: string;
  langue: string;
  genre: string;
  description: string;
  /** « provisoire » tant que la voix définitive n'est pas en service. */
  statut: "disponible" | "provisoire";
}

export interface AuditEvent {
  id: number;
  at: string;
  action: string; // session.created, session.refused, api_key.created, webhook.configured…
  acteur: "api" | "admin" | "systeme";
  cible: string;
  details: Record<string, unknown>;
}

export interface SessionInfo {
  session_id: string;
  mode: SessionMode;
  voice: string;
  ws_url: string;
  token: string;
  language: "en" | "fr";
  expires_at: string;
  form_schema: Record<string, unknown>;
}

export class VoiceToFormError extends Error {
  constructor(public status: number, public payload: unknown) {
    super(`Voice-to-Form API ${status}`);
  }
}

export class VoiceToForm {
  constructor(private baseUrl: string, private apiKey: string) {
    this.baseUrl = baseUrl.replace(/\/$/, "");
  }

  private async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const resp = await fetch(`${this.baseUrl}${path}`, {
      method,
      headers: { "X-API-Key": this.apiKey, "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
    const payload = await resp.json().catch(() => null);
    if (!resp.ok) throw new VoiceToFormError(resp.status, payload);
    return payload as T;
  }

  /** Crée une session live et renvoie le jeton à transmettre au frontend. */
  /** `mode` : "guide" (défaut, conversation), "ambiant" (écoute silencieuse jusqu'au récap)
   * ou "dictee" (le médecin dicte, questions ciblées seulement). */
  /** `patientConsent` : exigé en mode ambiant (texte à présenter : `consentText()`). */
  createSession(
    formId: string, mode: SessionMode = "guide", voice?: string,
    patientConsent?: { method: "oral" | "ecrit" | "plateforme"; obtained_at?: string },
  ): Promise<SessionInfo> {
    return this.request<SessionInfo>("POST", "/v1/integration/sessions", {
      form_id: formId, mode, ...(voice ? { voice } : {}),
      ...(patientConsent ? { patient_consent: patientConsent } : {}),
    });
  }

  /** Texte d'information du patient avant une session ambiante (versionné). */
  consentText(): Promise<{ version: string; langue: string; texte: string; methodes: { id: string; description: string }[] }> {
    return this.request("GET", "/v1/consent");
  }

  /** Voix proposées (identifiants stables, à passer à `createSession`). */
  listVoices(): Promise<{ default: string; voices: Voice[] }> {
    return this.request("GET", "/v1/voices");
  }

  /** Journal d'audit de la plateforme, du plus récent au plus ancien (pagination par `before`). */
  auditLog(limit = 50, before?: number): Promise<{ events: AuditEvent[]; next_before: number | null }> {
    const q = new URLSearchParams({ limit: String(limit), ...(before != null ? { before: String(before) } : {}) });
    return this.request("GET", `/v1/audit?${q}`);
  }

  /** Consommation par jour (UTC) : sessions, validées, minutes d'audio et de connexion. */
  usage(days = 30): Promise<{ depuis: string; jours: Record<string, unknown>[]; total: Record<string, number> }> {
    return this.request("GET", `/v1/usage?days=${days}`);
  }

  /** Modes de session et leur description. */
  listModes(): Promise<{ default: SessionMode; modes: { id: SessionMode; description: string }[] }> {
    return this.request("GET", "/v1/modes");
  }

  /** Récupère le formulaire final (404 tant que la session n'est pas terminée). */
  /** `format: "fhir"` : QuestionnaireResponse FHIR R4 au lieu du JSON Djeli. */
  getResult(sessionId: string, format: "json" | "fhir" = "json"): Promise<Record<string, unknown>> {
    const q = format === "fhir" ? "?format=fhir" : "";
    return this.request("GET", `/v1/integration/sessions/${sessionId}/result${q}`);
  }

  /** Définition du formulaire en Questionnaire FHIR R4. */
  getQuestionnaire(formId: string): Promise<Record<string, unknown>> {
    return this.request("GET", `/v1/integration/forms/${formId}?format=fhir`);
  }
}

// --- Webhooks (EPIC 16) -------------------------------------------------------
import { createHmac, timingSafeEqual } from "node:crypto";

export const WEBHOOK_TOLERANCE_S = 300;

export interface WebhookEvent {
  event_id: string;
  type: "form.updated" | "session.completed" | "session.incomplete" | "webhook.test";
  created_at: string;
  session_id?: string;
  form_id?: string;
  statut?: string;
  data?: Record<string, unknown>; // mode complet uniquement
}

/**
 * Vérifie un webhook Voice-to-Form.
 * @param rawBody corps BRUT reçu (Buffer/chaîne, avant JSON.parse)
 * @param timestamp en-tête X-VTF-Timestamp ; @param signature en-tête X-VTF-Signature
 * Accepte l'une des signatures `v1=` (deux pendant une rotation), comparées en temps constant,
 * et refuse un message de plus de `toleranceS` secondes (rejeu).
 */
export function verifySignature(
  secret: string,
  rawBody: string | Uint8Array,
  timestamp: string,
  signature: string,
  opts: { toleranceS?: number; now?: number } = {}
): boolean {
  const ts = Number.parseInt(timestamp, 10);
  if (!Number.isFinite(ts) || String(ts) !== String(timestamp).trim()) return false;
  const now = opts.now ?? Date.now() / 1000;
  if (Math.abs(now - ts) > (opts.toleranceS ?? WEBHOOK_TOLERANCE_S)) return false;
  const body = typeof rawBody === "string" ? Buffer.from(rawBody, "utf8") : Buffer.from(rawBody);
  const expected = createHmac("sha256", secret)
    .update(Buffer.concat([Buffer.from(`${ts}.`, "ascii"), body]))
    .digest("hex");
  const exp = Buffer.from(expected, "utf8");
  return (signature || "").split(",").some((part) => {
    const [scheme, value = ""] = part.trim().split("=", 2);
    const got = Buffer.from(value, "utf8");
    return scheme === "v1" && got.length === exp.length && timingSafeEqual(got, exp);
  });
}

/** Vérifie puis décode ; lève une erreur si la signature est refusée. */
export function parseWebhook(
  secret: string,
  rawBody: string | Uint8Array,
  headers: Record<string, string | undefined>,
  opts: { toleranceS?: number } = {}
): WebhookEvent {
  const h: Record<string, string> = {};
  for (const [k, v] of Object.entries(headers)) if (v !== undefined) h[k.toLowerCase()] = v;
  if (!verifySignature(secret, rawBody, h["x-vtf-timestamp"] ?? "", h["x-vtf-signature"] ?? "", opts)) {
    throw new Error("Signature de webhook invalide ou message trop ancien.");
  }
  const text = typeof rawBody === "string" ? rawBody : Buffer.from(rawBody).toString("utf8");
  return JSON.parse(text) as WebhookEvent;
}
