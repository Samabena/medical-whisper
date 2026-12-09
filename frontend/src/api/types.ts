export type Language = "en" | "fr";
export type FieldType = "string" | "text" | "date" | "int" | "number" | "enum" | "bool";
export type FormStatus = "draft" | "published";

export interface Account {
  id: number;
  nom: string;
  email_contact: string;
  langue: Language;
  persona_prompt: string;
  voice_prompt: string;
  actif: boolean;
  allowed_origins: string[];
  date_creation: string;
}

export interface ApiKey {
  id: number;
  label: string;
  key_masquee: string;
  actif: boolean;
  cree_a: string;
}

export interface KeyCreated {
  id: number;
  label: string;
  cle_en_clair: string;
  actif: boolean;
  cree_a: string;
}

export interface FieldDef {
  name: string;
  label: string;
  type: FieldType;
  required: boolean;
  enum_values: string[];
  description: string;
}

export interface FormDef {
  id: number | null;
  form_id: string;
  titre: string;
  version: number;
  statut: FormStatus;
  language: Language | null;
  fields: FieldDef[];
}

export interface SessionInfo {
  session_id: string;
  ws_url: string;
  token: string;
  language: Language;
  expires_at: string;
  form_schema: { fields: FieldDef[]; titre: string; form_id: string };
}

// --- Webhooks (EPIC 16) ------------------------------------------------------
export type WebhookMode = "leger" | "complet";
export type WebhookEvent = "form.updated" | "session.completed" | "session.incomplete";

export interface Webhook {
  url: string;
  events: WebhookEvent[];
  mode: WebhookMode;
  actif: boolean;
  rotation_en_cours: boolean;
  cree_a: string;
  secret_en_clair: string | null; // affiché une seule fois (création / régénération)
}

export interface WebhookDelivery {
  event_id: string;
  event_type: string;
  session_id: string | null;
  statut: "pending" | "delivered" | "abandoned" | "superseded";
  tentatives: number;
  derniere_erreur: string;
  prochain_essai: string | null;
  cree_a: string;
  maj_a: string;
}

// --- Lexique propre à chaque médecin (INNO-19.2) --------------------------------------
export type TermStatus = "propose" | "valide" | "rejete";

export interface PractitionerTerm {
  id: number;
  practitioner_id: string;
  term: string;
  domain: string;
  source: "epellation" | "correction" | "admin";
  statut: TermStatus;
  occurrences: number;
  cree_a: string;
  maj_a: string;
}

export interface PractitionerStats {
  practitioner_id: string;
  sessions: number;
  epellations: number;
  corrections: number;
}
