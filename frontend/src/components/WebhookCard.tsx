// Webhook d'un compte (EPIC 16) : URL HTTPS, événements, mode, secret affiché une seule fois,
// rotation, test et journal des livraisons (sans donnée clinique).
import { useEffect, useState } from "react";
import { ApiError, webhooksApi } from "../api/client";
import type { Webhook, WebhookDelivery, WebhookEvent, WebhookMode } from "../api/types";
import { Badge, Button, Card, CardHeader, Field } from "./ui";
import { IconCopy, IconPlay, IconTrash } from "./Icons";
import { useToast } from "./Toast";

const EVENTS: { id: WebhookEvent; label: string; hint: string }[] = [
  { id: "session.completed", label: "session.completed", hint: "Formulaire corrigé puis validé vocalement" },
  { id: "session.incomplete", label: "session.incomplete", hint: "Limite de tours, arrêt ou déconnexion" },
  { id: "form.updated", label: "form.updated", hint: "Champs remplis pendant la dictée (mode complet uniquement)" },
];

const STATUTS: Record<WebhookDelivery["statut"], { label: string; tone: "success" | "warning" | "neutral" | "info" }> = {
  delivered: { label: "Livré", tone: "success" },
  pending: { label: "En attente", tone: "info" },
  abandoned: { label: "Abandonné", tone: "warning" },
  superseded: { label: "Remplacé", tone: "neutral" },
};

export function WebhookCard({ accountId }: { accountId: number }) {
  const toast = useToast();
  const [webhook, setWebhook] = useState<Webhook | null>(null);
  const [indisponible, setIndisponible] = useState<string | null>(null);
  const [url, setUrl] = useState("");
  const [events, setEvents] = useState<WebhookEvent[]>(["session.completed", "session.incomplete"]);
  const [mode, setMode] = useState<WebhookMode>("leger");
  const [actif, setActif] = useState(true);
  const [secret, setSecret] = useState<string | null>(null);
  const [journal, setJournal] = useState<WebhookDelivery[]>([]);

  const appliquer = (w: Webhook | null) => {
    setWebhook(w);
    if (w) {
      setUrl(w.url);
      setEvents(w.events);
      setMode(w.mode);
      setActif(w.actif);
      if (w.secret_en_clair) setSecret(w.secret_en_clair);
    }
  };

  const recharger = () => {
    webhooksApi
      .get(accountId)
      .then((w) => {
        appliquer(w);
        if (w) webhooksApi.deliveries(accountId).then(setJournal).catch(() => {});
      })
      .catch((e) => {
        if (e instanceof ApiError && e.status === 503) setIndisponible(e.detail);
      });
  };
  useEffect(recharger, [accountId]);

  const erreur = (e: any) => toast("error", e?.message ?? "Échec.");

  const basculerEvent = (id: WebhookEvent, coche: boolean) => {
    const suivants = coche ? [...events, id] : events.filter((x) => x !== id);
    setEvents(suivants);
    if (id === "form.updated" && coche) setMode("complet"); // form.updated n'existe qu'en mode complet
  };

  const changerMode = (m: WebhookMode) => {
    setMode(m);
    if (m === "leger") setEvents(events.filter((x) => x !== "form.updated"));
  };

  const enregistrer = async () => {
    try {
      appliquer(await webhooksApi.save(accountId, { url, events, mode, actif }));
      toast("success", "Webhook enregistré.");
      recharger();
    } catch (e) {
      erreur(e);
    }
  };

  const regenerer = async () => {
    try {
      appliquer(await webhooksApi.rotateSecret(accountId));
      toast("success", "Nouveau secret généré. L'ancien reste valide jusqu'à son retrait.");
    } catch (e) {
      erreur(e);
    }
  };

  const retirerAncien = async () => {
    try {
      appliquer(await webhooksApi.retirePreviousSecret(accountId));
      toast("success", "Ancien secret retiré.");
    } catch (e) {
      erreur(e);
    }
  };

  const tester = async () => {
    try {
      const { event_id } = await webhooksApi.test(accountId);
      toast("success", `Test envoyé (${event_id}).`);
      setTimeout(recharger, 1500);
    } catch (e) {
      erreur(e);
    }
  };

  const supprimer = async () => {
    try {
      await webhooksApi.remove(accountId);
      setWebhook(null);
      setSecret(null);
      setJournal([]);
      setUrl("");
      toast("success", "Webhook supprimé.");
    } catch (e) {
      erreur(e);
    }
  };

  const copier = (text: string) => {
    navigator.clipboard?.writeText(text);
    toast("success", "Copié dans le presse-papiers.");
  };

  if (indisponible) {
    return (
      <Card>
        <CardHeader title="Webhook" sub="Notifications signées vers la plateforme médicale." />
        <div className="card-body"><p className="muted">{indisponible}</p></div>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader
        title="Webhook"
        sub="POST HTTPS signé (HMAC-SHA256) vers la plateforme à chaque événement."
        action={
          webhook && (
            <span className="row" style={{ gap: 8 }}>
              <Button variant="secondary" className="btn-sm" onClick={tester}><IconPlay size={15} /> Envoyer un test</Button>
              <Button variant="danger" className="btn-sm" onClick={supprimer}><IconTrash size={15} /> Supprimer</Button>
            </span>
          )
        }
      />
      <div className="card-body">
        {secret && (
          <div className="key-reveal">
            <div className="flex-1">
              <div className="subtle" style={{ color: "#cbd5e1", marginBottom: 4 }}>
                Secret de signature — copiez-le, il ne sera plus affiché.
              </div>
              <code>{secret}</code>
            </div>
            <Button variant="secondary" className="btn-sm" onClick={() => copier(secret)}><IconCopy size={15} /> Copier</Button>
          </div>
        )}
        <Field label="URL du webhook" hint="HTTPS obligatoire.">
          <input className="input" value={url} placeholder="https://plateforme.exemple/hooks/voice-to-form" onChange={(e) => setUrl(e.target.value)} />
        </Field>
        <div className="grid-2">
          <Field label="Événements">
            <div>
              {EVENTS.map((ev) => (
                <label key={ev.id} className="checkbox" title={ev.hint}>
                  <input type="checkbox" checked={events.includes(ev.id)} onChange={(e) => basculerEvent(ev.id, e.target.checked)} />
                  <span className="code-pill">{ev.label}</span> <span className="subtle">{ev.hint}</span>
                </label>
              ))}
            </div>
          </Field>
          <Field
            label="Contenu"
            hint={mode === "leger"
              ? "Identifiants et statut seulement : la plateforme récupère le résultat avec sa clé d'API. Aucune donnée clinique dans la file de réessais."
              : "Les valeurs du formulaire voyagent dans le webhook ; elles restent dans la file tant que la livraison n'a pas réussi."}
          >
            <select className="select" value={mode} onChange={(e) => changerMode(e.target.value as WebhookMode)}>
              <option value="leger">Léger (recommandé)</option>
              <option value="complet">Complet</option>
            </select>
          </Field>
        </div>
        <label className="checkbox">
          <input type="checkbox" checked={actif} onChange={(e) => setActif(e.target.checked)} />
          Webhook actif
        </label>
        <div className="row" style={{ gap: 8, marginTop: 12 }}>
          <Button variant="primary" onClick={enregistrer} disabled={!url}>
            {webhook ? "Enregistrer" : "Créer le webhook"}
          </Button>
          {webhook && <Button variant="secondary" onClick={regenerer}>Régénérer le secret</Button>}
          {webhook?.rotation_en_cours && (
            <Button variant="secondary" onClick={retirerAncien}>Retirer l'ancien secret</Button>
          )}
        </div>
        {webhook?.rotation_en_cours && (
          <p className="subtle" style={{ marginTop: 8 }}>
            Rotation en cours : chaque webhook porte deux signatures (nouveau et ancien secret).
          </p>
        )}
      </div>
      {webhook && (
        journal.length === 0 ? (
          <div className="card-body" style={{ paddingTop: 0 }}><p className="muted">Aucune livraison pour l'instant.</p></div>
        ) : (
          <table className="table">
            <thead><tr><th>Événement</th><th>Statut</th><th>Tentatives</th><th>Dernière erreur</th><th>Date</th></tr></thead>
            <tbody>
              {journal.map((d) => (
                <tr key={d.event_id}>
                  <td><span className="code-pill">{d.event_type}</span></td>
                  <td><Badge tone={STATUTS[d.statut].tone} dot>{STATUTS[d.statut].label}</Badge></td>
                  <td>{d.tentatives}</td>
                  <td className="subtle">{d.derniere_erreur || "—"}</td>
                  <td className="subtle">{new Date(d.maj_a).toLocaleString("fr-FR")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )
      )}
    </Card>
  );
}
