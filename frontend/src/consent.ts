// OPS-25.1 — Texte d'information du patient avant une session ambiante.
// Copie de backend/app/application/consent.py (GET /v1/consent) pour le widget, qui n'a pas
// de clé API : un test backend vérifie que version et texte sont identiques.
export const CONSENT_VERSION = "2026-12-fr-1";

export const CONSENT_TEXT_FR =
  "Pendant cette consultation, votre médecin utilise un assistant vocal qui écoute la " +
  "conversation pour remplir votre dossier médical. " +
  "Votre voix n'est pas enregistrée : le son sert seulement à remplir le dossier, puis il est " +
  "effacé à la fin de la consultation. Seul le dossier, vérifié par votre médecin, est conservé " +
  "par l'établissement, comme d'habitude. " +
  "Vous pouvez refuser : la consultation se déroulera normalement, sans l'assistant. " +
  "Vous pouvez aussi demander à l'arrêter à tout moment. " +
  "Ces informations vous sont données conformément à la loi n° 2013-450 relative à la " +
  "protection des données à caractère personnel.";

export type ConsentMethod = "oral" | "ecrit" | "plateforme";
export interface PatientConsent { method: ConsentMethod; obtained_at: string }

/** Consentement oral recueilli maintenant par le médecin. */
export const consentementOral = (): PatientConsent => ({ method: "oral", obtained_at: new Date().toISOString() });
