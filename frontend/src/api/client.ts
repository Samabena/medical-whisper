import type { PatientConsent } from "../consent";
// Client API typé : gère les jetons admin (access/refresh) avec rafraîchissement auto.
import type {
  Account,
  ApiKey,
  FieldDef,
  FormDef,
  KeyCreated,
  Language,
  PractitionerStats,
  PractitionerTerm,
  TermStatus,
  SessionInfo,
  Webhook,
  WebhookDelivery,
  WebhookEvent,
  WebhookMode,
} from "./types";

const ACCESS_KEY = "vtf_access";
const REFRESH_KEY = "vtf_refresh";

export class ApiError extends Error {
  constructor(public status: number, public detail: string) {
    super(detail);
  }
}

function getAccess(): string | null {
  return localStorage.getItem(ACCESS_KEY);
}
function getRefresh(): string | null {
  return localStorage.getItem(REFRESH_KEY);
}
export function setTokens(access: string, refresh?: string): void {
  localStorage.setItem(ACCESS_KEY, access);
  if (refresh) localStorage.setItem(REFRESH_KEY, refresh);
}
export function clearTokens(): void {
  localStorage.removeItem(ACCESS_KEY);
  localStorage.removeItem(REFRESH_KEY);
}
export function isAuthenticated(): boolean {
  return getAccess() !== null;
}

async function parse(resp: Response): Promise<any> {
  const text = await resp.text();
  const body = text ? JSON.parse(text) : null;
  if (!resp.ok) {
    const detail = body?.detail ?? body?.erreur ?? resp.statusText;
    throw new ApiError(resp.status, String(detail));
  }
  return body;
}

async function refreshAccess(): Promise<boolean> {
  const refresh = getRefresh();
  if (!refresh) return false;
  const resp = await fetch("/admin/api/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: refresh }),
  });
  if (!resp.ok) return false;
  const body = await resp.json();
  setTokens(body.access_token);
  return true;
}

// Appel authentifié admin (Bearer), avec un retry après refresh sur 401.
async function adminFetch(path: string, init: RequestInit = {}, retry = true): Promise<any> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string>),
  };
  const access = getAccess();
  if (access) headers["Authorization"] = `Bearer ${access}`;
  const resp = await fetch(path, { ...init, headers });
  if (resp.status === 401 && retry && (await refreshAccess())) {
    return adminFetch(path, init, false);
  }
  return parse(resp);
}

// --- Auth -----------------------------------------------------------------
export async function login(password: string): Promise<void> {
  const resp = await fetch("/admin/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password }),
  });
  const body = await parse(resp);
  setTokens(body.access_token, body.refresh_token);
}

// --- Comptes --------------------------------------------------------------
// --- Comité médical (OPS-25.4) ------------------------------------------------------------
export type Referentiel = "alertes" | "lexique";
export interface CommitteeMember { id: number; nom: string; specialite: string; actif: boolean; cree_a: string }
export interface CommitteeAvis {
  medecin: string; member_id: number; approuve: boolean; commentaire: string; le: string; saisi_par: string;
}
export interface ReferentielEtat {
  referentiel: Referentiel; version: string; statut: "validee" | "en_revue" | "refusee" | "brouillon";
  approbations: number; refus: number; requis: number; avis: CommitteeAvis[];
  contenu?: Record<string, any>;
}
export const committeeApi = {
  get: (): Promise<{ membres: CommitteeMember[]; referentiels: ReferentielEtat[] }> => adminFetch("/admin/api/committee"),
  addMember: (nom: string, specialite: string): Promise<CommitteeMember> =>
    adminFetch("/admin/api/committee/members", { method: "POST", body: JSON.stringify({ nom, specialite }) }),
  setActive: (id: number, actif: boolean): Promise<CommitteeMember> =>
    adminFetch(`/admin/api/committee/members/${id}`, { method: "PATCH", body: JSON.stringify({ actif }) }),
  referentiel: (ref: Referentiel): Promise<ReferentielEtat> => adminFetch(`/admin/api/committee/referentiels/${ref}`),
  decide: (ref: Referentiel, body: { version: string; member_id: number; approuve: boolean; commentaire: string }): Promise<ReferentielEtat> =>
    adminFetch(`/admin/api/committee/referentiels/${ref}/decisions`, { method: "POST", body: JSON.stringify(body) }),
};

export const accountsApi = {
  list: (): Promise<Account[]> => adminFetch("/admin/api/accounts"),
  get: (id: number): Promise<Account> => adminFetch(`/admin/api/accounts/${id}`),
  create: (data: { nom: string; email_contact: string; langue: Language }): Promise<Account> =>
    adminFetch("/admin/api/accounts", { method: "POST", body: JSON.stringify(data) }),
  update: (id: number, data: Partial<Account>): Promise<Account> =>
    adminFetch(`/admin/api/accounts/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
};

// --- Clés -----------------------------------------------------------------
export const keysApi = {
  list: (accountId: number): Promise<ApiKey[]> =>
    adminFetch(`/admin/api/accounts/${accountId}/keys`),
  create: (accountId: number, label: string): Promise<KeyCreated> =>
    adminFetch(`/admin/api/accounts/${accountId}/keys`, {
      method: "POST",
      body: JSON.stringify({ label }),
    }),
  revoke: (accountId: number, keyId: number): Promise<ApiKey> =>
    adminFetch(`/admin/api/accounts/${accountId}/keys/${keyId}`, { method: "DELETE" }),
};

// --- Formulaires ----------------------------------------------------------
export const formsApi = {
  list: (accountId: number): Promise<FormDef[]> =>
    adminFetch(`/admin/api/accounts/${accountId}/forms`),
  create: (
    accountId: number,
    data: { form_id: string; titre: string; langue: Language | null; fields: FieldDef[] }
  ): Promise<FormDef> =>
    adminFetch(`/admin/api/accounts/${accountId}/forms`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  update: (
    accountId: number,
    formId: string,
    data: { titre?: string; langue?: Language | null; fields?: FieldDef[] }
  ): Promise<FormDef> =>
    adminFetch(`/admin/api/accounts/${accountId}/forms/${formId}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    }),
  publish: (accountId: number, formId: string): Promise<FormDef> =>
    adminFetch(`/admin/api/accounts/${accountId}/forms/${formId}/publish`, { method: "POST" }),
};

// --- Intégration (test live, via clé API d'un compte) ---------------------
/** PROD-23.1 : guidé (conversation), ambiant (écoute silencieuse), dictée. */
export type SessionMode = "guide" | "ambiant" | "dictee";

export interface Hosting { donnees: "reelles" | "fictives"; region: string; avertissement: string | null }

export const integrationApi = {
  createSession: (apiKey: string, formId: string, mode: SessionMode = "guide", patientConsent?: PatientConsent): Promise<SessionInfo> =>
    fetch("/v1/integration/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-API-Key": apiKey },
      // OPS-25.1 : patient_consent exigé en mode ambiant.
      body: JSON.stringify({ form_id: formId, mode, ...(patientConsent ? { patient_consent: patientConsent } : {}) }),
    }).then(parse),
  /** OPS-25.2 : données réelles ou fictives sur cette instance, région de traitement. */
  hosting: (apiKey: string): Promise<Hosting> =>
    fetch("/v1/hosting", { headers: { "X-API-Key": apiKey } }).then(parse),
  listForms: (apiKey: string): Promise<{ form_id: string; titre: string }[]> =>
    fetch("/v1/integration/forms", { headers: { "X-API-Key": apiKey } }).then(parse),
};

// --- Portail développeurs (API-24.3) : authentifié par la clé API de la plateforme ----
export interface PortalKey {
  id: number; label: string; cle_masquee: string; sandbox: boolean; actif: boolean;
  cree_a: string; courante: boolean; cle_en_clair?: string;
}
export interface PortalOverview {
  compte: { nom: string; langue: string };
  cle: PortalKey;
  quotas: { sessions_par_jour: number | null; sessions_simultanees: number | null; sandbox_par_jour: number };
  aujourd_hui: { sessions: number; sessions_sandbox: number; ouvertes: number };
  webhooks_disponibles: boolean;
}
export interface PortalSession {
  session_id: string; form_id: string; statut: string; mode: SessionMode; voice: string | null;
  sandbox: boolean; cree_a: string; epellations: number; corrections: number;
}
export interface PortalDelivery {
  event_id: string; event_type: string; session_id: string | null; statut: string;
  tentatives: number; derniere_erreur: string; cree_a: string;
}
export interface PortalAuditEvent {
  id: number; at: string; action: string; acteur: string; cible: string; details: Record<string, unknown>;
}
export interface PortalUsageDay {
  jour: string; sessions: number; sessions_sandbox: number; validees: number;
  minutes_audio: number; minutes_connexion: number;
}
export interface PortalUsage {
  depuis: string; jours: PortalUsageDay[];
  total: Omit<PortalUsageDay, "jour">;
}
const keyFetch = (apiKey: string, path: string, init: RequestInit = {}) =>
  fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", "X-API-Key": apiKey, ...(init.headers || {}) },
  }).then(parse);
export const portalApi = {
  overview: (k: string): Promise<PortalOverview> => keyFetch(k, "/v1/portal/overview"),
  keys: (k: string): Promise<PortalKey[]> => keyFetch(k, "/v1/portal/keys"),
  createSandboxKey: (k: string, label: string): Promise<PortalKey> =>
    keyFetch(k, "/v1/portal/keys", { method: "POST", body: JSON.stringify({ label }) }),
  revokeKey: (k: string, id: number): Promise<PortalKey> =>
    keyFetch(k, `/v1/portal/keys/${id}`, { method: "DELETE" }),
  sessions: (k: string): Promise<PortalSession[]> => keyFetch(k, "/v1/sessions?limit=20"),
  webhook: (k: string): Promise<{ hote: string; events: string[]; mode: string; actif: boolean } | null> =>
    keyFetch(k, "/v1/webhook"),
  deliveries: (k: string): Promise<PortalDelivery[]> => keyFetch(k, "/v1/webhook/deliveries?limit=30"),
  testWebhook: (k: string): Promise<{ event_id: string }> => keyFetch(k, "/v1/webhook/test", { method: "POST" }),
  replay: (k: string, eventId: string): Promise<{ event_id: string }> =>
    keyFetch(k, `/v1/webhook/deliveries/${eventId}/replay`, { method: "POST" }),
  audit: (k: string): Promise<{ events: PortalAuditEvent[] }> => keyFetch(k, "/v1/audit?limit=50"),
  usage: (k: string, days = 30): Promise<PortalUsage> => keyFetch(k, `/v1/usage?days=${days}`),
};

// --- Webhooks (EPIC 16) ----------------------------------------------------
const wh = (accountId: number) => `/admin/api/accounts/${accountId}/webhook`;
export const webhooksApi = {
  get: (accountId: number): Promise<Webhook | null> => adminFetch(wh(accountId)),
  save: (
    accountId: number,
    data: { url: string; events: WebhookEvent[]; mode: WebhookMode; actif: boolean }
  ): Promise<Webhook> => adminFetch(wh(accountId), { method: "PUT", body: JSON.stringify(data) }),
  remove: (accountId: number): Promise<null> => adminFetch(wh(accountId), { method: "DELETE" }),
  rotateSecret: (accountId: number): Promise<Webhook> =>
    adminFetch(`${wh(accountId)}/secret`, { method: "POST" }),
  retirePreviousSecret: (accountId: number): Promise<Webhook> =>
    adminFetch(`${wh(accountId)}/secret/previous`, { method: "DELETE" }),
  test: (accountId: number): Promise<{ event_id: string }> =>
    adminFetch(`${wh(accountId)}/test`, { method: "POST" }),
  deliveries: (accountId: number): Promise<WebhookDelivery[]> =>
    adminFetch(`${wh(accountId)}/deliveries`),
};

// --- Lexique propre à chaque médecin (INNO-19.2) ------------------------------------
const pt = (accountId: number) => `/admin/api/accounts/${accountId}/practitioner-terms`;
export const practitionersApi = {
  domains: (): Promise<string[]> => adminFetch("/admin/api/practitioner-domains"),
  terms: (accountId: number, statut?: TermStatus): Promise<PractitionerTerm[]> =>
    adminFetch(statut ? `${pt(accountId)}?statut=${statut}` : pt(accountId)),
  add: (
    accountId: number,
    data: { practitioner_id: string; term: string; domain: string }
  ): Promise<PractitionerTerm> =>
    adminFetch(pt(accountId), { method: "POST", body: JSON.stringify(data) }),
  validate: (accountId: number, id: number): Promise<PractitionerTerm> =>
    adminFetch(`${pt(accountId)}/${id}/validate`, { method: "POST" }),
  reject: (accountId: number, id: number): Promise<PractitionerTerm> =>
    adminFetch(`${pt(accountId)}/${id}/reject`, { method: "POST" }),
  stats: (accountId: number): Promise<PractitionerStats[]> =>
    adminFetch(`/admin/api/accounts/${accountId}/practitioners/stats`),
};
