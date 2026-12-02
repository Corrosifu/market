import { useState } from "react";
import { getCategories, getProducts, type Product } from "../api/catalog";
import { formatAmount } from "../api/format";
import { useAnnouncement } from "../app/announcements";
import { useResource } from "../app/resource";
import { useSession } from "../app/session";
import { Empty, Failure, Loading, Stock } from "../components/Feedback";
import { ProductPhoto } from "../components/ProductPhoto";
import { SearchIcon } from "../components/Visuals";

const PAGE_SIZE = 20;
const MAX_PRODUCTS = 50;

export function categoryName(category: string) {
  return category.replaceAll("_", " ");
}

export function Catalog() {
  const { session } = useSession();
  const token = session?.token;
  const [draft, setDraft] = useState("");
  const [q, setQ] = useState("");
  const [category, setCategory] = useState("");
  const [first, setFirst] = useState(PAGE_SIZE);
  const categories = useResource(token ?? "", (signal) => getCategories({ token, signal }));
  const products = useResource(JSON.stringify([token, category, q, first]), async (signal) => ({
    ...await getProducts({ first, category, q }, { token, signal }), first,
  }), token ?? "");
  const categoryItems = "data" in categories.state ? categories.state.data.items : [];
  const productItems = "data" in products.state ? products.state.data.items : [];
  const count = productItems.length;
  const results = `${count} produit${count > 1 ? "s" : ""} affiché${count > 1 ? "s" : ""}`;
  useAnnouncement(products.state.kind === "ready" && !products.updating ? results : undefined);

  return <>
    <section className="hero">
      <svg className="hero-mark" viewBox="0 0 300 240" aria-hidden="true" focusable="false">
        <g transform="rotate(-8 185 120)">
          <circle cx={185} cy={120} r={64} /><path d="M185 18v204" />
        </g>
      </svg>
      <div className="hero-copy">
        <h1>Trouvez, commandez, suivez.</h1>
        <p>Parcourez le catalogue sans compte. Connectez-vous pour commander et suivre vos expéditions.</p>
      </div>
    </section>
    <section className="catalog-section" aria-labelledby="catalog-title">
      <div className="section-heading">
        <h2 id="catalog-title">Catalogue</h2>
        <button className="button" type="button" onClick={() => { products.refresh(); categories.refresh(); }}>
          Actualiser
        </button>
      </div>
      <div className="catalog-tools">
        <form className="search" role="search" onSubmit={(event) => {
          event.preventDefault();
          setFirst(PAGE_SIZE);
          setQ(draft.trim());
        }}>
          <label className="visually-hidden" htmlFor="search-products">Rechercher un produit</label>
          <div className="search-field">
            <SearchIcon />
            <input id="search-products" type="search" name="q" maxLength={100}
              placeholder="Rechercher un produit…" autoComplete="off" value={draft}
              onChange={(event) => setDraft(event.currentTarget.value)} />
          </div>
          <button type="submit" className="button">Rechercher</button>
        </form>
        <div className="field category-filter">
          <label htmlFor="category-filter">Catégorie</label>
          <select id="category-filter" className="filter" value={category} onChange={(event) => {
            setFirst(PAGE_SIZE);
            setCategory(event.currentTarget.value);
          }}>
            <option value="">Toutes les catégories</option>
            {category && !categoryItems.includes(category) && <option value={category}>{categoryName(category)}</option>}
            {categoryItems.map((item) => <option key={item} value={item}>{categoryName(item)}</option>)}
          </select>
        </div>
      </div>
      {categories.state.kind === "loading" && <Loading label="Chargement des catégories" />}
      {categories.state.kind === "error" && <Failure error={categories.state.error} retry={categories.refresh} />}
      {categories.state.kind === "stale" && <Failure error={categories.state.error} retry={categories.refresh} stale />}
      {categories.state.kind === "ready" && !categoryItems.length && <Empty>Aucune catégorie disponible.</Empty>}
      {products.state.kind === "loading" && <Loading label="Chargement des produits" />}
      {products.state.kind === "error" && <Failure error={products.state.error} retry={products.refresh} />}
      {products.state.kind === "stale" && <Failure error={products.state.error} retry={products.refresh} stale />}
      {products.updating && <p className="muted">Mise à jour des produits…</p>}
      {"data" in products.state && (productItems.length ? <>
        <p className="muted results">{results}</p>
        <ul className="product-grid" aria-busy={products.updating}>
          {productItems.map((product) => <li key={product.id}><ProductCard product={product} /></li>)}
        </ul>
        {productItems.length === products.state.data.first && products.state.data.first < MAX_PRODUCTS &&
          <button className="button" type="button" disabled={products.updating || products.state.kind === "stale"}
          onClick={() => setFirst(Math.min(first + PAGE_SIZE, MAX_PRODUCTS))}>Afficher plus de produits</button>}
        {productItems.length === MAX_PRODUCTS && <p className="muted">Affinez la recherche pour voir d’autres produits.</p>}
      </> : <Empty>Aucun produit trouvé.</Empty>)}
    </section>
  </>;
}

function ProductCard({ product }: { product: Product }) {
  return <article className="product-card">
    <ProductPhoto seed={product.id} title={product.title} image={product.images?.[0]} />
    <div className="product-card-body">
      <p className="category">{categoryName(product.category)}</p>
      <h3><a href={`#/produits/${encodeURIComponent(product.id)}`}>{product.title}</a></h3>
      <div className="product-card-meta">
        <span className="amount">{product.price ? formatAmount(product.price.amount) : "Prix indisponible"}</span>
        <Stock availability={product.availability} />
      </div>
    </div>
  </article>;
}
