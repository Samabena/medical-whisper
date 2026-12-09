// Lexique propre à chaque médecin (INNO-19.2) : termes proposés par les sessions (épellations,
// corrections) à valider, ajout direct par l'admin, indicateurs par médecin (pseudonyme).
import { useEffect, useState } from "react";
import { practitionersApi } from "../api/client";
import type { PractitionerStats, PractitionerTerm, TermStatus } from "../api/types";
import { Badge, Button, Card, CardHeader, Field } from "./ui";
import { IconCheck, IconPlus, IconX } from "./Icons";
import { useToast } from "./Toast";

const STATUTS: Record<TermStatus, { label: string; tone: "success" | "warning" | "neutral" }> = {
  propose: { label: "À valider", tone: "warning" },
  valide: { label: "Validé", tone: "success" },
  rejete: { label: "Rejeté", tone: "neutral" },
};

const SOURCES: Record<PractitionerTerm["source"], string> = {
  epellation: "Épellation",
  correction: "Correction",
  admin: "Admin",
};

export function PractitionerLexiconCard({ accountId }: { accountId: number }) {
  const toast = useToast();
  const [filtre, setFiltre] = useState<TermStatus | "">("propose");
  const [termes, setTermes] = useState<PractitionerTerm[]>([]);
  const [stats, setStats] = useState<PractitionerStats[]>([]);
  const [domaines, setDomaines] = useState<string[]>([]);
  const [ajout, setAjout] = useState({ practitioner_id: "", term: "", domain: "medicaments" });

  const recharger = () => {
    practitionersApi.terms(accountId, filtre || undefined).then(setTermes).catch(() => {});
    practitionersApi.stats(accountId).then(setStats).catch(() => {});
  };
  useEffect(recharger, [accountId, filtre]);
  useEffect(() => {
    practitionersApi.domains().then(setDomaines).catch(() => {});
  }, []);

  const erreur = (e: any) => toast("error", e?.message ?? "Échec.");

  const statuer = async (t: PractitionerTerm, ok: boolean) => {
    try {
      await (ok ? practitionersApi.validate(accountId, t.id) : practitionersApi.reject(accountId, t.id));
      toast("success", ok ? `« ${t.term} » validé.` : `« ${t.term} » rejeté.`);
      recharger();
    } catch (e) {
      erreur(e);
    }
  };

  const ajouter = async () => {
    try {
      await practitionersApi.add(accountId, ajout);
      toast("success", "Terme ajouté et validé.");
      setAjout({ ...ajout, term: "" });
      recharger();
    } catch (e) {
      erreur(e);
    }
  };

  return (
    <Card>
      <CardHeader
        title="Lexique des médecins"
        sub="Termes appris des épellations et corrections, utilisés une fois validés. Aucun nom de personne."
        action={
          <select className="select" value={filtre} onChange={(e) => setFiltre(e.target.value as TermStatus | "")}>
            <option value="propose">À valider</option>
            <option value="valide">Validés</option>
            <option value="rejete">Rejetés</option>
            <option value="">Tous</option>
          </select>
        }
      />
      <div className="card-body">
        <div className="grid-2">
          <Field label="Médecin (pseudonyme)" hint="Identifiant opaque fourni par la plateforme, jamais un nom.">
            <input className="input" value={ajout.practitioner_id} placeholder="dr-7f3a" onChange={(e) => setAjout({ ...ajout, practitioner_id: e.target.value })} />
          </Field>
          <Field label="Domaine">
            <select className="select" value={ajout.domain} onChange={(e) => setAjout({ ...ajout, domain: e.target.value })}>
              {domaines.map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
          </Field>
        </div>
        <div className="row" style={{ gap: 8 }}>
          <input className="input flex-1" value={ajout.term} placeholder="Terme (ex. Amoxyl, HTA maligne)" onChange={(e) => setAjout({ ...ajout, term: e.target.value })} />
          <Button variant="primary" onClick={ajouter} disabled={!ajout.practitioner_id || !ajout.term}><IconPlus size={16} /> Ajouter</Button>
        </div>
      </div>
      {termes.length === 0 ? (
        <div className="card-body" style={{ paddingTop: 0 }}><p className="muted">Aucun terme dans cette liste.</p></div>
      ) : (
        <table className="table">
          <thead><tr><th>Terme</th><th>Domaine</th><th>Médecin</th><th>Source</th><th>Vu</th><th>Statut</th><th></th></tr></thead>
          <tbody>
            {termes.map((t) => (
              <tr key={t.id}>
                <td className="cell-strong">{t.term}</td>
                <td><span className="code-pill">{t.domain}</span></td>
                <td className="subtle">{t.practitioner_id}</td>
                <td className="subtle">{SOURCES[t.source]}</td>
                <td>{t.occurrences}×</td>
                <td><Badge tone={STATUTS[t.statut].tone} dot>{STATUTS[t.statut].label}</Badge></td>
                <td className="actions">
                  {t.statut !== "valide" && <Button variant="secondary" className="btn-sm" onClick={() => statuer(t, true)}><IconCheck size={15} /> Valider</Button>}
                  {t.statut !== "rejete" && <Button variant="danger" className="btn-sm" onClick={() => statuer(t, false)}><IconX size={15} /> Rejeter</Button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {stats.length > 0 && (
        <div className="card-body">
          <div className="subtle" style={{ marginBottom: 6 }}>Épellations et corrections par médecin</div>
          <table className="table">
            <thead><tr><th>Médecin</th><th>Sessions</th><th>Épellations</th><th>Corrections</th></tr></thead>
            <tbody>
              {stats.map((s) => (
                <tr key={s.practitioner_id}>
                  <td className="subtle">{s.practitioner_id}</td>
                  <td>{s.sessions}</td>
                  <td>{s.epellations} <span className="subtle">({(s.epellations / Math.max(1, s.sessions)).toFixed(1)}/session)</span></td>
                  <td>{s.corrections} <span className="subtle">({(s.corrections / Math.max(1, s.sessions)).toFixed(1)}/session)</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
