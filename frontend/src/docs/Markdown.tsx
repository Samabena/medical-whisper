// Rendu du guide d'intégration (integration.md). Sous-ensemble de Markdown, sans dépendance :
// titres ## et ###, paragraphes, listes, cases à cocher, tableaux, citations, blocs de code.
// Le texte passe par React (jamais d'innerHTML). Des blocs de code qui se suivent deviennent
// des onglets (curl / Python / TypeScript), sauf si l'un d'eux est une réponse JSON.
import { useState, type ReactNode } from "react";
import { CodeBlock, Tabs } from "../components/ui";

type Bloc =
  | { t: "h2" | "h3" | "p" | "quote"; texte: string }
  | { t: "ul" | "ol" | "check"; items: string[] }
  | { t: "table"; tete: string[]; lignes: string[][] }
  | { t: "code"; blocs: { langue: string; code: string }[] };

const NOMS: Record<string, string> = {
  bash: "curl", python: "Python", typescript: "TypeScript", javascript: "JavaScript", html: "HTML", json: "JSON",
};

export const ancre = (titre: string) =>
  titre.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

const cellules = (l: string) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

export function analyser(md: string): Bloc[] {
  const lignes = md.replace(/\r\n/g, "\n").split("\n");
  const blocs: Bloc[] = [];
  let i = 0;
  const prendre = (re: RegExp) => {
    const pris: string[] = [];
    while (i < lignes.length && re.test(lignes[i])) pris.push(lignes[i++].replace(re, ""));
    return pris;
  };
  while (i < lignes.length) {
    const l = lignes[i];
    if (!l.trim()) { i++; continue; }
    if (l.startsWith("```")) {
      const langue = l.slice(3).trim();
      const code: string[] = [];
      for (i++; i < lignes.length && !lignes[i].startsWith("```"); i++) code.push(lignes[i]);
      i++;
      const bloc = { langue, code: code.join("\n") };
      const avant = blocs[blocs.length - 1];
      if (avant?.t === "code" && langue !== "json" && avant.blocs.every((b) => b.langue !== "json")) avant.blocs.push(bloc);
      else blocs.push({ t: "code", blocs: [bloc] });
    } else if (l.startsWith("### ")) { blocs.push({ t: "h3", texte: l.slice(4) }); i++; }
    else if (l.startsWith("## ")) { blocs.push({ t: "h2", texte: l.slice(3) }); i++; }
    else if (l.startsWith("|")) {
      const tete = cellules(l);
      i += 2; // ligne de titre et ligne de séparation
      const rangs: string[][] = [];
      while (i < lignes.length && lignes[i].startsWith("|")) rangs.push(cellules(lignes[i++]));
      blocs.push({ t: "table", tete, lignes: rangs });
    } else if (/^- \[ \] /.test(l)) blocs.push({ t: "check", items: prendre(/^- \[ \] /) });
    else if (/^- /.test(l)) blocs.push({ t: "ul", items: prendre(/^- /) });
    else if (/^\d+\. /.test(l)) blocs.push({ t: "ol", items: prendre(/^\d+\. /) });
    else if (/^> ?/.test(l)) blocs.push({ t: "quote", texte: prendre(/^> ?/).join(" ") });
    else { blocs.push({ t: "p", texte: l }); i++; }
  }
  return blocs;
}

/** `code`, **gras** (qui peut contenir du code) et [lien](/chemin). */
function enLigne(texte: string): ReactNode[] {
  return texte.split(/(`[^`]+`|\*\*.+?\*\*|\[[^\]]+\]\([^)]+\))/g).filter(Boolean).map((m, i) => {
    if (m.startsWith("`")) return <code key={i}>{m.slice(1, -1)}</code>;
    if (m.startsWith("**")) return <strong key={i}>{enLigne(m.slice(2, -2))}</strong>;
    const lien = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(m);
    return lien ? <a key={i} href={lien[2]}>{lien[1]}</a> : m;
  });
}

function Code({ blocs }: { blocs: { langue: string; code: string }[] }) {
  const [actif, setActif] = useState(0);
  const b = blocs[actif];
  const nom = (l: string) => NOMS[l] ?? l;
  return (
    <div>
      {blocs.length > 1 && (
        <Tabs active={String(actif)} onChange={(k) => setActif(Number(k))}
          tabs={blocs.map((x, i) => ({ key: String(i), label: nom(x.langue) }))} />
      )}
      <CodeBlock language={nom(b.langue)} code={b.code} />
    </div>
  );
}

export function Markdown({ blocs }: { blocs: Bloc[] }) {
  return (
    <>
      {blocs.map((b, i) => {
        switch (b.t) {
          case "h2": return <h2 key={i} id={ancre(b.texte)}>{enLigne(b.texte)}</h2>;
          case "h3": return <h3 key={i} id={ancre(b.texte)}>{enLigne(b.texte)}</h3>;
          case "p": return <p key={i}>{enLigne(b.texte)}</p>;
          case "quote": return <div key={i} className="guide-note">{enLigne(b.texte)}</div>;
          case "ul": return <ul key={i}>{b.items.map((x, j) => <li key={j}>{enLigne(x)}</li>)}</ul>;
          case "ol": return <ol key={i}>{b.items.map((x, j) => <li key={j}>{enLigne(x)}</li>)}</ol>;
          case "check": return (
            <ul key={i} className="guide-check">
              {b.items.map((x, j) => <li key={j}><label><input type="checkbox" /><span>{enLigne(x)}</span></label></li>)}
            </ul>
          );
          case "table": return (
            <div key={i} className="guide-table">
              <table>
                <thead><tr>{b.tete.map((c, j) => <th key={j}>{enLigne(c)}</th>)}</tr></thead>
                <tbody>{b.lignes.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k}>{enLigne(c)}</td>)}</tr>)}</tbody>
              </table>
            </div>
          );
          case "code": return <Code key={i} blocs={b.blocs} />;
        }
      })}
    </>
  );
}
