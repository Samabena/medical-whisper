// Modal de création/édition d'un formulaire — onglets « Éditeur » (champ par champ)
// et « JSON » (import par collage/fichier, export). Utilisé par FormsPage.
import { useRef, useState } from "react";
import type { FormEvent } from "react";
import { formsApi } from "../api/client";
import type { FieldDef, FieldType, FormDef, Language } from "../api/types";
import { EXEMPLE_JSON, formToJson, parseFormJson } from "../utils/formJson";
import { Button, Field, Modal, Tabs } from "./ui";
import { IconPlus, IconTrash, IconUpload } from "./Icons";
import { useToast } from "./Toast";

const TYPES: FieldType[] = ["string", "text", "date", "int", "number", "enum", "bool"];
const emptyField = (): FieldDef => ({
  name: "", label: "", type: "string", required: false, enum_values: [], description: "",
});

export function FormEditorModal({
  accountId,
  initial,
  onClose,
  onSaved,
}: {
  accountId: number;
  /** Absent = création ; présent = édition (pré-rempli). */
  initial?: FormDef;
  onClose: () => void;
  onSaved: () => void;
}) {
  const editing = !!initial;
  const [tab, setTab] = useState<"editor" | "json">("editor");
  const [formId, setFormId] = useState(initial?.form_id ?? "");
  const [titre, setTitre] = useState(initial?.titre ?? "");
  // Lecture API = `language`, écriture = `langue` (asymétrie assumée).
  const [langue, setLangue] = useState<Language | "">(initial?.language ?? "");
  const [fields, setFields] = useState<FieldDef[]>(
    initial?.fields?.length ? initial.fields.map((f) => ({ ...f })) : [emptyField()]
  );
  const [jsonText, setJsonText] = useState("");
  const [jsonErrors, setJsonErrors] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const toast = useToast();

  const setField = (i: number, patch: Partial<FieldDef>) =>
    setFields((fs) => fs.map((f, j) => (j === i ? { ...f, ...patch } : f)));

  const applyJson = (text: string) => {
    const { value, errors } = parseFormJson(text);
    setJsonErrors(errors);
    if (!value) return;
    if (editing && value.form_id !== initial!.form_id) {
      setJsonErrors([
        `Le \`form_id\` du JSON (« ${value.form_id} ») diffère de celui du formulaire édité ` +
          `(« ${initial!.form_id} ») — l'identifiant ne peut pas changer en édition.`,
      ]);
      return;
    }
    setFormId(value.form_id);
    setTitre(value.titre);
    setLangue(value.langue ?? "");
    setFields(value.fields);
    setTab("editor");
    toast("success", "JSON appliqué à l'éditeur — vérifiez puis enregistrez.");
  };

  const importFile = (file: File) => {
    const reader = new FileReader();
    reader.onload = () => applyJson(String(reader.result ?? ""));
    reader.readAsText(file);
  };

  const generateJson = () => {
    setJsonText(
      formToJson({
        id: null, version: initial?.version ?? 1, statut: initial?.statut ?? "draft",
        form_id: formId, titre, language: (langue || null) as Language | null, fields,
      })
    );
    setJsonErrors([]);
  };

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      const payload = { titre, langue: (langue || null) as Language | null, fields: fields.filter((f) => f.name) };
      if (editing) {
        await formsApi.update(accountId, initial!.form_id, payload);
        toast(
          "success",
          initial!.statut === "published"
            ? `Nouvelle version brouillon v${initial!.version + 1} créée — publiez-la pour la mettre en service.`
            : "Formulaire mis à jour."
        );
      } else {
        await formsApi.create(accountId, { form_id: formId, ...payload });
        toast("success", "Formulaire créé (brouillon).");
      }
      onSaved();
      onClose();
    } catch (err: any) {
      toast("error", err?.message ?? "Enregistrement impossible.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title={editing ? `Modifier « ${initial!.titre} »` : "Nouveau formulaire"}
      wide
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Annuler</Button>
          <Button variant="primary" loading={busy} disabled={!formId || !titre} onClick={save as any}>
            {editing ? "Enregistrer" : "Créer le brouillon"}
          </Button>
        </>
      }
    >
      {editing && initial!.statut === "published" && (
        <div className="notice">
          Ce formulaire est <strong>publié</strong> : l'enregistrement créera une nouvelle
          version brouillon (v{initial!.version + 1}) — la version publiée reste en service
          jusqu'à publication de la nouvelle.
        </div>
      )}

      <div style={{ marginBottom: 14 }}>
        <Tabs
          active={tab}
          onChange={(k) => setTab(k as "editor" | "json")}
          tabs={[
            { key: "editor", label: "Éditeur" },
            { key: "json", label: "JSON" },
          ]}
        />
      </div>

      {tab === "editor" ? (
        <form onSubmit={save}>
          <div className="grid-2">
            <Field label="Identifiant (slug)" hint={editing ? "Non modifiable en édition." : "Référencé par le client à la création de session."}>
              <input className="input" placeholder="consultation" value={formId}
                onChange={(e) => setFormId(e.target.value)} disabled={editing} autoFocus={!editing} />
            </Field>
            <Field label="Titre">
              <input className="input" placeholder="Consultation médicale" value={titre} onChange={(e) => setTitre(e.target.value)} />
            </Field>
          </div>
          <Field label="Langue" hint={editing ? "En édition, une langue vide est conservée telle quelle (impossible de revenir à « langue du compte »)." : "Vide = langue du compte."}>
            <select className="select" value={langue} onChange={(e) => setLangue(e.target.value as Language | "")}>
              <option value="">Langue du compte</option>
              <option value="fr">Français</option>
              <option value="en">English</option>
            </select>
          </Field>

          <div className="between" style={{ margin: "18px 0 8px" }}>
            <span className="label">Champs</span>
            <Button variant="secondary" className="btn-sm" type="button" onClick={() => setFields((fs) => [...fs, emptyField()])}>
              <IconPlus size={15} /> Ajouter
            </Button>
          </div>
          <div className="stack">
            {fields.map((f, i) => (
              <div className="card card-pad" key={i} style={{ background: "var(--surface-2)" }}>
                <div className="row">
                  <input className="input flex-1" placeholder="nom" value={f.name} onChange={(e) => setField(i, { name: e.target.value })} />
                  <input className="input flex-1" placeholder="Étiquette" value={f.label} onChange={(e) => setField(i, { label: e.target.value })} />
                  <select className="select" value={f.type} onChange={(e) => setField(i, { type: e.target.value as FieldType })}>
                    {TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
                  </select>
                  <label className="checkbox">
                    <input type="checkbox" checked={f.required} onChange={(e) => setField(i, { required: e.target.checked })} /> requis
                  </label>
                  <button type="button" className="icon-btn" onClick={() => setFields((fs) => fs.filter((_, j) => j !== i))}>
                    <IconTrash size={16} />
                  </button>
                </div>
                <input className="input mt-2" placeholder="Description (guide l'agent vocal et l'extraction)" value={f.description}
                  onChange={(e) => setField(i, { description: e.target.value })} />
                {f.type === "enum" && (
                  <input className="input mt-2" placeholder="valeurs autorisées, séparées par des virgules" value={f.enum_values.join(",")}
                    onChange={(e) => setField(i, { enum_values: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })} />
                )}
              </div>
            ))}
          </div>
        </form>
      ) : (
        <div>
          <p className="subtle" style={{ marginTop: 0 }}>
            Collez un JSON de formulaire (ou importez un fichier), puis « Appliquer à l'éditeur ».
            L'enregistrement se fait depuis l'onglet Éditeur ou avec le bouton principal.
          </p>
          <textarea
            className="input json-textarea"
            placeholder={EXEMPLE_JSON}
            value={jsonText}
            onChange={(e) => { setJsonText(e.target.value); setJsonErrors([]); }}
            spellCheck={false}
          />
          {jsonErrors.length > 0 && (
            <ul className="error-list">
              {jsonErrors.map((e, i) => <li key={i}>{e}</li>)}
            </ul>
          )}
          <div className="row mt-2">
            <Button variant="primary" type="button" disabled={!jsonText.trim()} onClick={() => applyJson(jsonText)}>
              Appliquer à l'éditeur
            </Button>
            <Button variant="secondary" type="button" onClick={() => fileRef.current?.click()}>
              <IconUpload size={15} /> Importer un fichier…
            </Button>
            <Button variant="ghost" type="button" onClick={generateJson}>
              Générer depuis l'éditeur
            </Button>
            <input
              ref={fileRef}
              type="file"
              accept=".json,application/json"
              style={{ display: "none" }}
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) importFile(file);
                e.target.value = "";
              }}
            />
          </div>
        </div>
      )}
    </Modal>
  );
}
