// OPS-25.4 — Comité médical : 3 médecins valident la table des alertes et chaque version du lexique.
// Les médecins n'ont pas de compte : l'administrateur consigne leur avis après relecture.
import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { committeeApi, type CommitteeMember, type Referentiel, type ReferentielEtat } from "../api/client";
import { Badge, Button, Card, CardHeader, EmptyState, Field, Loading, Modal, PageHeader, Tabs } from "../components/ui";
import { IconAccounts, IconPlus } from "../components/Icons";
import { useToast } from "../components/Toast";

const NOMS: Record<Referentiel, string> = { alertes: "Table des alertes", lexique: "Lexique" };
const STATUTS: Record<ReferentielEtat["statut"], { label: string; tone: "success" | "warning" | "neutral" | "info" }> = {
  validee: { label: "Validée", tone: "success" },
  en_revue: { label: "En revue", tone: "info" },
  refusee: { label: "Refusée", tone: "warning" },
  brouillon: { label: "Brouillon", tone: "neutral" },
};

export function CommitteePage() {
  const [membres, setMembres] = useState<CommitteeMember[] | null>(null);
  const [refs, setRefs] = useState<ReferentielEtat[]>([]);
  const [ouvert, setOuvert] = useState<Referentiel | null>(null);
  const [nouveau, setNouveau] = useState(false);
  const toast = useToast();

  const recharger = () =>
    committeeApi.get().then((r) => { setMembres(r.membres); setRefs(r.referentiels); })
      .catch((e) => { setMembres([]); toast("error", e?.message ?? "Comité illisible."); });
  useEffect(() => { void recharger(); }, []);

  const basculer = async (m: CommitteeMember) => {
    try { await committeeApi.setActive(m.id, !m.actif); await recharger(); }
    catch (e: any) { toast("error", e?.message ?? "Modification impossible."); }
  };

  if (membres === null) return <Loading />;
  const actifs = membres.filter((m) => m.actif);

  return (
    <div>
      <PageHeader
        title="Comité médical"
        sub="Avant toute mise en service avec de vrais patients, trois médecins valident la table des alertes et chaque version du lexique. Toute modification crée une nouvelle version à revalider."
        actions={<Button variant="primary" onClick={() => setNouveau(true)}><IconPlus size={16} /> Ajouter un médecin</Button>}
      />

      <div className="card-grid" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: 16, marginBottom: 16 }}>
        {refs.map((r) => (
          <Card key={r.referentiel}>
            <CardHeader
              title={NOMS[r.referentiel]}
              sub={`Version ${r.version}`}
              action={<Badge tone={STATUTS[r.statut].tone} dot>{STATUTS[r.statut].label}</Badge>}
            />
            <div style={{ padding: "0 20px 20px", display: "flex", flexDirection: "column", gap: 10 }}>
              <p className="subtle">
                {r.approbations} approbation{r.approbations > 1 ? "s" : ""} sur {r.requis}
                {r.refus ? ` · ${r.refus} refus` : ""}
              </p>
              {r.avis.map((a) => (
                <p key={a.member_id} style={{ fontSize: 13 }}>
                  <strong>{a.medecin}</strong> : {a.approuve ? "approuve" : "refuse"}
                  {a.commentaire && <span className="subtle"> · « {a.commentaire} »</span>}
                </p>
              ))}
              <div><Button onClick={() => setOuvert(r.referentiel)}>Relire et consigner un avis</Button></div>
            </div>
          </Card>
        ))}
      </div>

      <Card>
        <CardHeader title="Médecins du comité" sub="Seuls les médecins actifs comptent dans la validation." />
        {membres.length === 0 ? (
          <EmptyState icon={<IconAccounts size={24} />} title="Aucun médecin"
            sub="Ajoutez les médecins référents qui relisent les alertes et le lexique." />
        ) : (
          <table className="table">
            <thead><tr><th>Nom</th><th>Spécialité</th><th>Statut</th><th></th></tr></thead>
            <tbody>
              {membres.map((m) => (
                <tr key={m.id}>
                  <td className="cell-strong">{m.nom}</td>
                  <td className="cell-muted">{m.specialite || "—"}</td>
                  <td>{m.actif ? <Badge tone="success" dot>Actif</Badge> : <Badge tone="neutral" dot>Inactif</Badge>}</td>
                  <td className="actions"><Button size="sm" variant="ghost" onClick={() => void basculer(m)}>{m.actif ? "Désactiver" : "Réactiver"}</Button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      {nouveau && <NouveauMedecin onClose={() => setNouveau(false)} onDone={() => { setNouveau(false); void recharger(); }} />}
      {ouvert && <Relecture referentiel={ouvert} medecins={actifs} onClose={() => setOuvert(null)} onDone={() => { setOuvert(null); void recharger(); }} />}
    </div>
  );
}

function NouveauMedecin({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [nom, setNom] = useState("");
  const [specialite, setSpecialite] = useState("");
  const toast = useToast();
  const envoyer = async (e: FormEvent) => {
    e.preventDefault();
    try { await committeeApi.addMember(nom, specialite); toast("success", "Médecin ajouté."); onDone(); }
    catch (err: any) { toast("error", err?.message ?? "Ajout impossible."); }
  };
  return (
    <Modal title="Ajouter un médecin" onClose={onClose}
      footer={<><Button onClick={onClose}>Annuler</Button><Button variant="primary" type="submit" form="dj-medecin" disabled={!nom.trim()}>Ajouter</Button></>}>
      <form id="dj-medecin" onSubmit={envoyer}>
        <Field label="Nom"><input className="input" value={nom} onChange={(e) => setNom(e.target.value)} placeholder="Dr Aya Koné" autoFocus /></Field>
        <Field label="Spécialité"><input className="input" value={specialite} onChange={(e) => setSpecialite(e.target.value)} placeholder="Médecine générale" /></Field>
      </form>
    </Modal>
  );
}

function Relecture({ referentiel, medecins, onClose, onDone }: {
  referentiel: Referentiel; medecins: CommitteeMember[]; onClose: () => void; onDone: () => void;
}) {
  const [etat, setEtat] = useState<ReferentielEtat | null>(null);
  const [memberId, setMemberId] = useState<number | "">(medecins[0]?.id ?? "");
  const [approuve, setApprouve] = useState(true);
  const [commentaire, setCommentaire] = useState("");
  const [onglet, setOnglet] = useState("");
  const toast = useToast();
  useEffect(() => { committeeApi.referentiel(referentiel).then(setEtat).catch((e) => toast("error", e?.message ?? "Contenu illisible.")); }, [referentiel]);

  const envoyer = async () => {
    if (!etat || memberId === "") return;
    try {
      await committeeApi.decide(referentiel, { version: etat.version, member_id: memberId, approuve, commentaire });
      toast("success", "Avis consigné."); onDone();
    } catch (e: any) { toast("error", e?.message ?? "Avis refusé."); }
  };

  const domaines = etat?.contenu?.domaines ? Object.keys(etat.contenu.domaines) : [];
  const actif = onglet || domaines[0] || "";
  return (
    <Modal wide title={`${NOMS[referentiel]} · version ${etat?.version ?? "…"}`} onClose={onClose}
      footer={<><Button onClick={onClose}>Fermer</Button>
        <Button variant="primary" onClick={() => void envoyer()} disabled={!etat || memberId === "" || (!approuve && !commentaire.trim())}>Consigner l'avis</Button></>}>
      {!etat ? <Loading /> : (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <div style={{ maxHeight: 360, overflow: "auto", border: "1px solid var(--border, #e5e7eb)", borderRadius: 10 }}>
            {referentiel === "alertes" ? <ContenuAlertes c={etat.contenu ?? {}} /> : (
              <>
                <Tabs tabs={domaines.map((d) => ({ key: d, label: `${d} (${etat.contenu!.domaines[d].length})` }))} active={actif} onChange={setOnglet} />
                <table className="table">
                  <thead><tr><th>Terme</th><th>Type</th><th>Code / sens</th></tr></thead>
                  <tbody>
                    {(etat.contenu!.domaines[actif] ?? []).map((e: any, i: number) => (
                      <tr key={i}><td className="cell-strong">{e.terme}</td><td className="cell-muted">{e.type || "—"}</td><td className="cell-muted">{[e.code, e.sens].filter(Boolean).join(" · ") || "—"}</td></tr>
                    ))}
                  </tbody>
                </table>
              </>
            )}
          </div>
          {medecins.length === 0 ? <p className="subtle">Ajoutez d'abord un médecin actif.</p> : (
            <>
              <Field label="Médecin">
                <select className="select" value={memberId} onChange={(e) => setMemberId(Number(e.target.value))}>
                  {medecins.map((m) => <option key={m.id} value={m.id}>{m.nom}{m.specialite ? ` · ${m.specialite}` : ""}</option>)}
                </select>
              </Field>
              <Field label="Avis">
                <div style={{ display: "flex", gap: 8 }}>
                  <Button variant={approuve ? "primary" : "secondary"} onClick={() => setApprouve(true)}>Approuve</Button>
                  <Button variant={!approuve ? "primary" : "secondary"} onClick={() => setApprouve(false)}>Refuse</Button>
                </div>
              </Field>
              <Field label={approuve ? "Commentaire (facultatif)" : "Motif du refus (obligatoire)"}>
                <textarea className="input" rows={3} value={commentaire} onChange={(e) => setCommentaire(e.target.value)} />
              </Field>
            </>
          )}
        </div>
      )}
    </Modal>
  );
}

function ContenuAlertes({ c }: { c: Record<string, any> }) {
  return (
    <div>
      <table className="table">
        <thead><tr><th>Constante</th><th>Minimum</th><th>Maximum</th><th>Unité</th></tr></thead>
        <tbody>
          {(c.constantes ?? []).map((k: any) => (
            <tr key={k.code}><td className="cell-strong">{k.libelle}</td><td>{k.minimum}</td><td>{k.maximum}</td><td className="cell-muted">{k.unite}</td></tr>
          ))}
        </tbody>
      </table>
      <table className="table">
        <thead><tr><th>Classe (allergie ↔ prescription)</th><th>Molécules reconnues</th></tr></thead>
        <tbody>
          {Object.entries(c.classes ?? {}).map(([k, v]) => (
            <tr key={k}><td className="cell-strong">{k}</td><td className="cell-muted">{(v as string[]).join(", ")}</td></tr>
          ))}
        </tbody>
      </table>
      <table className="table">
        <thead><tr><th>Nom commercial (doublons)</th><th>DCI</th></tr></thead>
        <tbody>
          {Object.entries(c.dci ?? {}).map(([k, v]) => <tr key={k}><td>{k}</td><td className="cell-muted">{String(v)}</td></tr>)}
        </tbody>
      </table>
      <p className="subtle" style={{ padding: "8px 12px" }}>Dates : aucune date avant {c.annee_min} ; naissance et dernières règles dans le passé ; consultation et examen jamais dans le futur.</p>
    </div>
  );
}
