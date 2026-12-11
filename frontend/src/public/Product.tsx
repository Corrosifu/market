import { useState } from "react";
import { getProduct, type Product } from "../api/catalog";
import { Price } from "../components/Price";
import { useAnnounce } from "../app/announcements";
import { MAX_QUANTITY, type CartLine } from "../app/cart";
import { useResource } from "../app/resource";
import { useSession } from "../app/session";
import { Empty, Failure, Loading, Stock } from "../components/Feedback";
import { ProductPhoto } from "../components/ProductPhoto";
import { attributeLabel, categoryLabel, valueLabel } from "../app/labels";

export function ProductPage({ id, add }: { id: string; add: (line: CartLine) => string | null }) {
  const { session } = useSession();
  const token = session?.token;
  const product = useResource(JSON.stringify([id, token]), (signal) => getProduct(id, { token, signal }));

  return <div className="stack">
    <a className="text-link" href="#/">Retour au catalogue</a>
    {product.state.kind === "loading" && <Loading label="Chargement du produit" />}
    {product.state.kind === "error" && <Failure error={product.state.error} retry={product.refresh} />}
    {product.state.kind === "stale" && <Failure error={product.state.error} retry={product.refresh} stale />}
    {"data" in product.state && <ProductDetail key={product.state.data.id} product={product.state.data} add={add} />}
  </div>;
}

function ProductDetail({ product, add }: { product: Product; add: (line: CartLine) => string | null }) {
  const announce = useAnnounce();
  const [message, setMessage] = useState<{ text: string; kind: "success" | "error" }>();
  const { sku, title, price } = product;
  const outOfStock = product.availability === "out_of_stock";
  const canAdd = Boolean(sku && price && !outOfStock && product.in_stock !== false && product.status === "active");

  return <div className="split">
    <ProductGallery product={product} />
    <section className="stack">
      <div className="stack compact">
        <p className="category">{categoryLabel(product.category)}</p>
        <h1>{title}</h1>
        <div className="row">
          <strong className="detail-price"><Price price={price} className="" /></strong>
          <Stock availability={product.availability} />
        </div>
        {product.description && <p>{product.description}</p>}
      </div>
      {canAdd || outOfStock ? <form className="quantity-form" onSubmit={(event) => {
        event.preventDefault();
        if (!canAdd || !sku) return;
        const quantity = Number(new FormData(event.currentTarget).get("quantity"));
        const error = add({ sku, title, quantity, unitAmount: price?.amount });
        const text = error ?? "Produit ajouté au panier.";
        setMessage({ text, kind: error ? "error" : "success" });
        if (!error) announce(text);
      }}>
        {canAdd ? <div className="field">
          <label htmlFor="quantity">Quantité</label>
          <input id="quantity" name="quantity" type="number" min={1} max={MAX_QUANTITY} step={1} defaultValue={1} required />
        </div> : <p className="muted" id="stock-explanation">Ce produit est épuisé.</p>}
        <button className="button primary" type="submit" disabled={!canAdd}
          aria-describedby={outOfStock ? "stock-explanation" : undefined}>Ajouter au panier</button>
      </form> : <p className="muted">Ce produit ne peut pas être ajouté au panier.</p>}
      {message && <div className="row">
        <p role={message.kind === "error" ? "alert" : undefined}>{message.text}</p>
        <a className="text-link" href="#/panier">Voir le panier</a>
      </div>}
      <Attributes product={product} />
    </section>
  </div>;
}

function ProductGallery({ product }: { product: Product }) {
  const [selectedUrl, setSelectedUrl] = useState<string>();
  const { images = [], id, title } = product;
  const selected = images.find((image) => image.url === selectedUrl) ?? images[0];

  return <div className="stack compact">
    <div className="product-feature"><ProductPhoto seed={id} title={title} image={selected} /></div>
    {images.length > 1 && <div className="row gallery" role="group" aria-label="Photos du produit">
      {images.map((image, index) => <button key={image.url} type="button" className="gallery-option"
        aria-label={`Afficher la photo ${index + 1}`} aria-pressed={image === selected}
        onClick={() => setSelectedUrl(image.url)}>
        <ProductPhoto seed={id} title="" image={image} />
      </button>)}
    </div>}
  </div>;
}

function Attributes({ product }: { product: Product }) {
  const attributes = Object.entries(product.attributes);

  return <section className="panel stack compact" aria-labelledby="attributes-title">
    <h2 id="attributes-title">Caractéristiques</h2>
    {attributes.length ? <dl className="details">
      {attributes.map(([name, value]) => <div key={name}>
        <dt>{attributeLabel(name)}</dt><dd>{attributeValue(value)}</dd>
      </div>)}
    </dl> : <Empty>Aucune caractéristique renseignée.</Empty>}
  </section>;
}

function attributeValue(value: unknown): string {
  if (value === null || value === undefined) return "Non renseigné";
  if (typeof value === "boolean") return value ? "Oui" : "Non";
  if (Array.isArray(value)) return value.map(attributeValue).join(", ");
  if (typeof value === "string") return valueLabel(value);
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}
