// Guide d'intégration, public (aucun secret) : il s'adresse aux développeurs des plateformes.
// Le texte vit dans docs/integration.md, seule source ; l'adresse de cette instance y remplace
// https://VOTRE-DJELI, pour que les exemples se copient tels quels.
import { useEffect, useMemo } from "react";
import { AdminLink, Logo } from "../components/Brand";
import { analyser, ancre, Markdown } from "../docs/Markdown";
import source from "../docs/integration.md?raw";
import "../demo/demo.css";
import "../docs/guide.css";

export function DocsPage() {
  const blocs = useMemo(() => analyser(source.split("https://VOTRE-DJELI").join(window.location.origin)), []);
  const sections = blocs.flatMap((b) => (b.t === "h2" ? [b.texte] : []));
  // Arrivée sur /docs#webhooks : la page est rendue après la lecture de l'ancre par le navigateur.
  useEffect(() => { document.getElementById(window.location.hash.slice(1))?.scrollIntoView(); }, []);

  return (
    <div className="dj">
      <header className="dj-header">
        <span className="dj-brand"><Logo /> djeli <span className="dj-kicker">documentation</span></span>
        <span style={{ flex: 1 }} />
        <a className="dj-btn dj-btn-ghost" href="/v1/docs" target="_blank" rel="noreferrer">Référence API</a>
        <a className="dj-btn dj-btn-primary" href="/dev">Portail développeurs</a>
        <AdminLink />
      </header>
      <div className="guide">
        <nav className="guide-nav" aria-label="Sommaire">
          {sections.map((s) => <a key={s} href={`#${ancre(s)}`}>{s}</a>)}
        </nav>
        <main className="guide-corps">
          <h1>Intégrer Djeli à votre plateforme</h1>
          <Markdown blocs={blocs} />
        </main>
      </div>
    </div>
  );
}
