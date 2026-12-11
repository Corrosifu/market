import { getProducts, type Product } from "../api/catalog";
import { useResource } from "../app/resource";
import { Empty, Loading } from "../components/Feedback";
import { ProductPhoto } from "../components/ProductPhoto";
import { Price } from "../components/Price";

const SCAN = 100;

/** Pas de route « promotions » : on filtre la liste produits sur price.discount_percent. */
export function Deals() {
  const { state } = useResource("deals", (signal) => getProducts({ first: SCAN, category: "", q: "" }, { signal }));
  const deals = "data" in state ? state.data.items.filter((p: Product) => p.price?.discount_percent != null) : [];
  return <section className="stack" aria-labelledby="deals-title">
    <h1 id="deals-title">Promotions</h1>
    {state.kind === "loading" && <Loading label="Chargement des promotions" />}
    {state.kind === "error" && <div className="feedback failure" role="alert">Promotions indisponibles pour le moment.</div>}
    {"data" in state && (deals.length === 0 ? <Empty>Aucune promotion en cours.</Empty>
      : <ul className="product-grid">{deals.map((product) => <li key={product.id}>
        <article className="product-card">
          <ProductPhoto seed={product.id} title={product.title} image={product.images?.[0]} />
          <div className="product-card-body">
            <h3><a href={`#/produits/${encodeURIComponent(product.id)}`}>{product.title}</a></h3>
            <div className="product-card-meta"><Price price={product.price} /></div>
          </div>
        </article>
      </li>)}</ul>)}
  </section>;
}
