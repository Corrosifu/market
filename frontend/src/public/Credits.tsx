import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { getImageCredits, type ImageCredit } from "../api/credits";
import { useAnnounce } from "../app/announcements";
import { useResource } from "../app/resource";
import { Empty, Loading } from "../components/Feedback";

const PAGE_SIZE = 50;

export function Credits() {
  const { state } = useResource("image-credits", getImageCredits);
  return <section className="stack" aria-labelledby="credits-title">
    <h1 id="credits-title">Crédits des images</h1>
    {state.kind === "loading" && <Loading label="Chargement des crédits" />}
    {state.kind === "error" && <div className="feedback failure" role="alert">
      Crédits indisponibles : les photos ne sont pas chargées sur cette pile
    </div>}
    {"data" in state && (state.data.length ? <CreditList credits={state.data} />
      : <Empty>Aucun crédit disponible.</Empty>)}
  </section>;
}

function CreditList({ credits }: { credits: ImageCredit[] }) {
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const previousButton = useRef<HTMLButtonElement>(null);
  const nextButton = useRef<HTMLButtonElement>(null);
  const focusAfterPaging = useRef<typeof previousButton | null>(null);
  const announce = useAnnounce();
  const matches = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase("fr");
    return needle ? credits.filter(({ title, author }) =>
      title.toLocaleLowerCase("fr").includes(needle) || author.toLocaleLowerCase("fr").includes(needle)
    ) : credits;
  }, [credits, query]);
  const count = matches.length;
  const pages = Math.ceil(count / PAGE_SIZE);
  const start = (page - 1) * PAGE_SIZE;

  useEffect(() => {
    announce(`${count} résultat${count > 1 ? "s" : ""}`);
  }, [announce, count, query]);

  useLayoutEffect(() => {
    focusAfterPaging.current?.current?.focus();
    focusAfterPaging.current = null;
  }, [page]);

  return <>
    <label className="field credits-search">
      Rechercher par titre ou auteur
      <input type="search" value={query} onChange={(event) => {
        setQuery(event.target.value);
        setPage(1);
      }} />
    </label>
    {pages === 0 ? <Empty>Aucun crédit trouvé.</Empty> : <>
      <p className="muted">Image redimensionnée et recompressée</p>
      <nav className="row" aria-label="Pagination des crédits">
        <button ref={previousButton} type="button" className="button" disabled={page === 1}
          onClick={() => {
            if (page === 2) focusAfterPaging.current = nextButton;
            setPage(page - 1);
          }}>Précédente</button>
        <span className="muted" role="status">Page {page} sur {pages}</span>
        <button ref={nextButton} type="button" className="button" disabled={page === pages}
          onClick={() => {
            if (page + 1 === pages) focusAfterPaging.current = previousButton;
            setPage(page + 1);
          }}>Suivante</button>
      </nav>
      <table className="credits-table">
        <caption className="visually-hidden">Attributions des photos du catalogue</caption>
        <thead><tr>
          <th scope="col">Titre</th><th scope="col">Auteur</th>
          <th scope="col">Licence</th><th scope="col">Source</th>
        </tr></thead>
        <tbody>
          {matches.slice(start, start + PAGE_SIZE).map((credit) => <tr key={credit.key}>
            <th scope="row">{credit.title || "Sans titre"}</th>
            <td>{credit.author || "Non renseigné"}</td>
            <td><CreditLink url={credit.license_url} label={credit.license} /></td>
            <td><CreditLink url={credit.page_url} label="Page source" fallback="Non renseignée"
              accessibleLabel={`Page source : ${credit.title || credit.key}`} /></td>
          </tr>)}
        </tbody>
      </table>
    </>}
  </>;
}

function webUrl(value: unknown) {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}

function CreditLink({ url, label, fallback = label, accessibleLabel }: {
  url: unknown; label: string; fallback?: string; accessibleLabel?: string;
}) {
  const href = webUrl(url);
  if (!href) return fallback;
  return <a className="text-link" href={href} target="_blank" rel="noopener noreferrer"
    aria-label={`${accessibleLabel ?? label} (nouvel onglet)`}>{label}</a>;
}
