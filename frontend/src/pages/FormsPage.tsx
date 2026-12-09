import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { formsApi } from "../api/client";
import type { FormDef } from "../api/types";
import { formToJson } from "../utils/formJson";
import { Badge, Button, Card, EmptyState, Loading, PageHeader } from "../components/ui";
import { FormEditorModal } from "../components/FormEditorModal";
import { IconArrowLeft, IconCheck, IconDownload, IconEdit, IconForm, IconPlus } from "../components/Icons";
import { useToast } from "../components/Toast";

export function FormsPage() {
  const { id } = useParams();
  const accountId = Number(id);
  const [forms, setForms] = useState<FormDef[] | null>(null);
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<FormDef | null>(null);
  const toast = useToast();

  const reload = () => formsApi.list(accountId).then(setForms).catch(() => setForms([]));
  useEffect(() => {
    reload();
  }, [accountId]);

  // La liste renvoie TOUTES les versions : « Modifier » ne s'affiche que sur la
  // plus récente de chaque form_id (le PATCH backend cible toujours celle-ci).
  const latestVersions = useMemo(() => {
    const latest = new Map<string, number>();
    for (const f of forms ?? []) {
      latest.set(f.form_id, Math.max(latest.get(f.form_id) ?? 0, f.version));
    }
    return latest;
  }, [forms]);

  const publish = async (fid: string) => {
    await formsApi.publish(accountId, fid);
    toast("success", "Formulaire publié.");
    reload();
  };

  const exportJson = (f: FormDef) => {
    const blob = new Blob([formToJson(f)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${f.form_id}-v${f.version}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div>
      <PageHeader
        breadcrumb={<><Link to="/accounts">Comptes</Link><span style={{ transform: "rotate(180deg)", display: "inline-flex" }}><IconArrowLeft size={12} /></span><Link to={`/accounts/${accountId}`}>Compte</Link><span style={{ transform: "rotate(180deg)", display: "inline-flex" }}><IconArrowLeft size={12} /></span><span>Formulaires</span></>}
        title="Formulaires"
        sub="Construisez les formulaires médicaux remplis par la voix — à la main ou par import JSON."
        actions={<Button variant="primary" onClick={() => setCreating(true)}><IconPlus size={16} /> Nouveau formulaire</Button>}
      />

      <Card>
        {forms === null ? (
          <Loading />
        ) : forms.length === 0 ? (
          <EmptyState icon={<IconForm size={24} />} title="Aucun formulaire" sub="Créez et publiez un formulaire pour le rendre disponible aux clients."
            action={<Button variant="primary" onClick={() => setCreating(true)}><IconPlus size={16} /> Nouveau formulaire</Button>} />
        ) : (
          <table className="table">
            <thead><tr><th>Identifiant</th><th>Titre</th><th>Version</th><th>Statut</th><th></th></tr></thead>
            <tbody>
              {forms.map((f) => (
                <tr key={`${f.form_id}-${f.version}`}>
                  <td><span className="code-pill">{f.form_id}</span></td>
                  <td className="cell-strong">{f.titre}</td>
                  <td className="cell-muted">v{f.version}</td>
                  <td>{f.statut === "published" ? <Badge tone="success" dot>Publié</Badge> : <Badge tone="warning" dot>Brouillon</Badge>}</td>
                  <td className="actions">
                    {f.version === latestVersions.get(f.form_id) && (
                      <Button variant="secondary" className="btn-sm" onClick={() => setEditing(f)}>
                        <IconEdit size={15} /> Modifier
                      </Button>
                    )}
                    <Button variant="ghost" className="btn-sm" onClick={() => exportJson(f)} title="Exporter en JSON">
                      <IconDownload size={15} /> JSON
                    </Button>
                    {f.statut === "draft" && (
                      <Button variant="secondary" className="btn-sm" onClick={() => publish(f.form_id)}>
                        <IconCheck size={15} /> Publier
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      {creating && (
        <FormEditorModal accountId={accountId} onClose={() => setCreating(false)} onSaved={reload} />
      )}
      {editing && (
        <FormEditorModal accountId={accountId} initial={editing} onClose={() => setEditing(null)} onSaved={reload} />
      )}
    </div>
  );
}
