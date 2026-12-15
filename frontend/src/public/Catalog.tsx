import { useState } from "react";
import { getCategories, getProducts, type Product } from "../api/catalog";
import { Price } from "../components/Price";
import { useAnnouncement } from "../app/announcements";
import { categoryLabel } from "../app/labels";
import { queryParam, useRoute } from "../app/navigation";
import { useResource } from "../app/resource";
import { useSession } from "../app/session";
import { Empty, Failure, Loading, Stock } from "../components/Feedback";
import { ProductPhoto } from "../components/ProductPhoto";

const PAGE_SIZE = 20;
const MAX_PRODUCTS = 50;

export const categoryName = categoryLabel;

export function Catalog() {
  const { session } = useSession();
  const token = session?.token;
  const { path } = useRoute();
  const q = queryParam(path, "q");
  const category = queryParam(path, "categorie");
  // Le nombre de produits affichés repart de la première page dès que la recherche ou la catégorie change.
  const filterKey = JSON.stringify([q, category]);
  const [shown, setShown] = useState({ key: filterKey, first: PAGE_SIZE });
  const first = shown.key === filterKey ? shown.first : PAGE_SIZE;
  const setFirst = (count: number) => setShown({ key: filterKey, first: count });
  const categories = useResource(token ?? "", (signal) => getCategories({ token, signal }));
  const products = useResource(JSON.stringify([token, category, q, first]), async (signal) => ({
    ...await getProducts({ first, category, q }, { token, signal }), first,
  }), token ?? "");
  const categoryItems = "data" in categories.state ? categories.state.data.items : [];
  const productItems = "data" in products.state ? products.state.data.items : [];
  const count = productItems.length;
  const results = `${count} produit${count > 1 ? "s" : ""} affiché${count > 1 ? "s" : ""}`;
  useAnnouncement(products.state.kind === "ready" && !products.updating ? results : undefined);

  return <div className="storefront">
    <nav className="category-nav" aria-label="Catégories">
      <h2 className="category-nav-title">Catégories</h2>
      <ul>
        <li><a href={`#/${q ? `?q=${encodeURIComponent(q)}` : ""}`} aria-current={category ? undefined : "true"}>Toutes les catégories</a></li>
        {(category && !categoryItems.includes(category) ? [category, ...categoryItems] : categoryItems).map((item) => <li key={item}>
          <a href={`#/?${new URLSearchParams({ ...(q ? { q } : {}), categorie: item })}`}
            aria-current={item === category ? "true" : undefined}>{categoryName(item)}</a>
        </li>)}
      </ul>
    </nav>
    <div className="storefront-main">
    <section className="hero">
      <svg className="hero-mark" viewBox="0 0 300 240" aria-hidden="true" focusable="false">
        <g transform="rotate(-8 185 120)">
          <circle cx={185} cy={120} r={64} pathLength={1} /><path d="M185 18v204" pathLength={1} />
        </g>
      </svg>
      <div className="hero-copy">
        <h1>Le tour du monde, livré chez vous.</h1>
        <p>Parcourez le catalogue sans compte. Connectez-vous pour commander et suivre chaque étape de vos expéditions, du hub jusqu’à votre porte.</p>
      </div>
    </section>
    <section className="catalog-section" aria-labelledby="catalog-title">
      <div className="section-heading">
        <h2 id="catalog-title">Catalogue</h2>
        <button className="button" type="button" onClick={() => { products.refresh(); categories.refresh(); }}>
          Actualiser
        </button>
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
    </div>
  </div>;
}

function ProductCard({ product }: { product: Product }) {
  return <article className="product-card">
    <ProductPhoto seed={product.id} title={product.title} image={product.images?.[0]} />
    <div className="product-card-body">
      <p className="category">{categoryName(product.category)}</p>
      <h3><a href={`#/produits/${encodeURIComponent(product.id)}`}>{product.title}</a></h3>
      <div className="product-card-meta">
        <Price price={product.price} />
        <Stock availability={product.availability} />
      </div>
    </div>
  </article>;
}
