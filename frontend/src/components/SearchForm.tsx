import { useEffect, useState } from "react";
import { navigate, queryParam, useRoute } from "../app/navigation";
import { SearchIcon } from "./Visuals";

/** Recherche de l'en-tête : elle écrit la requête dans l'adresse (#/?q=…), le catalogue la lit. */
export function SearchForm() {
  const { path } = useRoute();
  const current = queryParam(path, "q");
  const [draft, setDraft] = useState(current);
  useEffect(() => setDraft(current), [current]);

  return <form className="search" role="search" onSubmit={(event) => {
    event.preventDefault();
    const params = new URLSearchParams();
    const query = draft.trim();
    const category = queryParam(path, "categorie");
    if (query) params.set("q", query);
    if (category) params.set("categorie", category);
    navigate(`/${params.size ? `?${params}` : ""}`);
  }}>
    <label className="visually-hidden" htmlFor="search-products">Rechercher un produit</label>
    <div className="search-field">
      <SearchIcon />
      <input id="search-products" type="search" name="q" maxLength={100}
        placeholder="Rechercher un produit…" autoComplete="off" value={draft}
        onChange={(event) => setDraft(event.currentTarget.value)} />
    </div>
    <button type="submit" className="button">Rechercher</button>
  </form>;
}
