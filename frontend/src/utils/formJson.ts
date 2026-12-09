// Import/export JSON d'un formulaire — module pur (sans React).
// Miroir de la validation backend (422) pour donner des erreurs lisibles AVANT l'appel API.
import type { FieldDef, FieldType, FormDef, Language } from "../api/types";

const TYPES: FieldType[] = ["string", "text", "date", "int", "number", "enum", "bool"];
const LANGUES: Language[] = ["fr", "en"];

export interface ParsedForm {
  form_id: string;
  titre: string;
  langue: Language | null;
  fields: FieldDef[];
}

export interface ParseResult {
  value: ParsedForm | null;
  errors: string[];
}

/** Parse + normalise + valide un JSON de formulaire (accepte `langue` OU `language`). */
export function parseFormJson(text: string): ParseResult {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch (e: any) {
    return { value: null, errors: [`JSON invalide : ${e?.message ?? "erreur de syntaxe"}`] };
  }
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
    return { value: null, errors: ["Le JSON doit être un objet { form_id, titre, fields… }."] };
  }
  const obj = raw as Record<string, unknown>;
  const errors: string[] = [];

  const form_id = typeof obj.form_id === "string" ? obj.form_id.trim() : "";
  if (!form_id) errors.push("`form_id` (slug) est obligatoire.");

  const titre = typeof obj.titre === "string" ? obj.titre.trim() : "";
  if (!titre) errors.push("`titre` est obligatoire.");

  // Écriture API = `langue`, lecture/export = `language` : on accepte les deux.
  const langueBrute = obj.langue ?? obj.language ?? null;
  let langue: Language | null = null;
  if (langueBrute != null && langueBrute !== "") {
    if (LANGUES.includes(langueBrute as Language)) langue = langueBrute as Language;
    else errors.push(`Langue "${String(langueBrute)}" invalide (attendu : fr, en ou null).`);
  }

  const fieldsBruts = obj.fields;
  const fields: FieldDef[] = [];
  if (!Array.isArray(fieldsBruts) || fieldsBruts.length === 0) {
    errors.push("`fields` doit être un tableau non vide de champs.");
  } else {
    const noms = new Set<string>();
    fieldsBruts.forEach((f, i) => {
      const pos = `Champ ${i + 1}`;
      if (typeof f !== "object" || f === null || Array.isArray(f)) {
        errors.push(`${pos} : doit être un objet { name, label, type… }.`);
        return;
      }
      const c = f as Record<string, unknown>;
      const name = typeof c.name === "string" ? c.name.trim() : "";
      const ref = name ? `${pos} (${name})` : pos;
      if (!name) errors.push(`${pos} : \`name\` est obligatoire.`);
      else if (noms.has(name.toLowerCase())) errors.push(`${ref} : nom dupliqué.`);
      else noms.add(name.toLowerCase());

      const type = (typeof c.type === "string" ? c.type : "string") as FieldType;
      if (!TYPES.includes(type)) {
        errors.push(`${ref} : type "${String(c.type)}" invalide (attendu : ${TYPES.join(", ")}).`);
      }
      const enum_values = Array.isArray(c.enum_values)
        ? c.enum_values.map((v) => String(v).trim()).filter(Boolean)
        : [];
      if (type === "enum" && enum_values.length === 0) {
        errors.push(`${ref} : le type enum exige des \`enum_values\` non vides.`);
      }
      if (type !== "enum" && enum_values.length > 0) {
        errors.push(`${ref} : \`enum_values\` n'est autorisé que pour le type enum.`);
      }
      fields.push({
        name,
        label: typeof c.label === "string" && c.label.trim() ? c.label.trim() : name,
        type: TYPES.includes(type) ? type : "string",
        required: c.required === true,
        enum_values,
        description: typeof c.description === "string" ? c.description : "",
      });
    });
  }

  if (errors.length > 0) return { value: null, errors };
  return { value: { form_id, titre, langue, fields }, errors: [] };
}

/** Exporte un formulaire sous LA MÊME forme que l'import (round-trip garanti). */
export function formToJson(f: FormDef): string {
  return JSON.stringify(
    {
      form_id: f.form_id,
      titre: f.titre,
      langue: f.language,
      fields: f.fields.map((c) => ({
        name: c.name,
        label: c.label,
        type: c.type,
        required: c.required,
        enum_values: c.enum_values,
        description: c.description,
      })),
    },
    null,
    2
  );
}

/** JSON d'exemple affiché dans l'onglet import (aide à la prise en main). */
export const EXEMPLE_JSON = JSON.stringify(
  {
    form_id: "consultation",
    titre: "Consultation médicale",
    langue: "fr",
    fields: [
      { name: "nom", label: "Nom du patient", type: "string", required: true },
      { name: "age", label: "Âge", type: "int", required: true },
      {
        name: "gravite",
        label: "Gravité",
        type: "enum",
        required: false,
        enum_values: ["faible", "moyenne", "élevée"],
      },
      { name: "motif", label: "Motif de consultation", type: "text", required: true },
    ],
  },
  null,
  2
);
