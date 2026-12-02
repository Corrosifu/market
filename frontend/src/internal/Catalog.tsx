import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { getCategories, getProducts, type Product } from "../api/catalog";
import { request } from "../api/client";
import { formatAmount } from "../api/format";
import { useResource } from "../app/resource";
import { useSession } from "../app/session";
import { Empty, Stock } from "../components/Feedback";
import { Dialog } from "./Dialog";
import { mutationMessage } from "./Fields";
import { ProductForm } from "./ProductForm";
import { ResourceFeedback } from "./ResourceFeedback";

export function CatalogTab({ token }: { token: string }) {
  const role = useSession().session?.role;
  const canWrite = role === "admin" || role === "catalog_manager";
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [status, setStatus] = useState("all");
  const [editor, setEditor] = useState<{ product?: Product }>();
  const [message, setMessage] = useState("");
  const [deletion, setDeletion] = useState<Product>();
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<string>();
  const newProduct = useRef<HTMLButtonElement>(null);
  const dialogTrigger = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    const trigger = dialogTrigger.current;
    if (editor || deletion || !trigger) return;
    dialogTrigger.current = null;
    if (trigger.isConnected && !trigger.disabled) trigger.focus();
    else newProduct.current?.closest("[role=tabpanel]")?.querySelector("h2")?.focus();
  }, [editor, deletion]);
  const [focusToolbar, setFocusToolbar] = useState(false);
  useEffect(() => {
    if (!focusToolbar) return;
    if (newProduct.current?.disabled) newProduct.current.closest<HTMLElement>("[role=tabpanel]")?.focus();
    else newProduct.current?.focus();
    setFocusToolbar(false);
  }, [focusToolbar]);
  const filters = { first: 50, category, q: query };
  const key = JSON.stringify([category, query, canWrite]);
  const categories = useResource("categories", (signal) => getCategories({ token, signal }), "categories");
  const products = useResource(key, (signal) => {
    if (!canWrite) return getProducts(filters, { token, signal });
    const params = new URLSearchParams({ first: String(filters.first), include_archived: "true" });
    if (category) params.set("category", category);
    if (query) params.set("q", query);
    return request<{ items: Product[] }>(`/v1/catalog/products?${params}`, { token, signal });
  }, key);
  const categoryNames = "data" in categories.state ? categories.state.data.items : [];
  const items = "data" in products.state ? products.state.data.items : undefined;
  const visible = items?.filter((product) => status === "all" || product.status === status);

  async function changeStatus(product: Product, action: "archive" | "restore" | "delete") {
    if (pending) return;
    setPending(true);
    setFailure(undefined);
    setMessage("");
    const id = encodeURIComponent(product.id);
    try {
      if (action === "delete") {
        await request<void>(`/v1/catalog/products/${id}`, { token, method: "DELETE" });
        setDeletion(undefined);
      } else {
        await request(`/v1/catalog/products/${id}/${action}`, { token, method: "POST" });
      }
      setMessage({ archive: "Produit archivé.", restore: "Produit réactivé.", delete: "Produit supprimé." }[action]);
      if (action !== "delete" && status !== "all") setFocusToolbar(true);
      products.refresh();
    } catch (error) {
      setFailure(mutationMessage(error));
    } finally {
      setPending(false);
    }
  }

  return <>
    <div className="internal-catalog-tools">
      <form className="internal-tools" role="search" aria-label="Filtrer le catalogue" onSubmit={(event) => {
        event.preventDefault();
        const next = search.trim();
        if (next === query) products.refresh();
        else setQuery(next);
      }}>
        <label className="field internal-search">Rechercher un produit
          <input type="search" value={search} maxLength={100} onChange={(event) => setSearch(event.target.value)} />
        </label>
        <button className="button" type="submit">Rechercher</button>
        <label className="field">Catégorie
          <select className="filter" value={category} onChange={(event) => setCategory(event.target.value)}>
            <option value="">Toutes les catégories</option>
            {categoryNames.map((name) => <option key={name}>{name}</option>)}
          </select>
        </label>
        {canWrite && <label className="field">Statut
          <select className="filter" value={status} onChange={(event) => setStatus(event.target.value)}>
            <option value="all">Tous les statuts</option>
            <option value="active">Actifs</option>
            <option value="inactive">Inactifs</option>
          </select>
        </label>}
      </form>
      {canWrite && <button className="button primary" type="button" ref={newProduct} disabled={!categoryNames.length || pending}
        onClick={(event) => {
          dialogTrigger.current = event.currentTarget;
          setFailure(undefined);
          setEditor({});
        }}>Nouveau produit</button>}
    </div>
    <p className={message ? "feedback" : "visually-hidden"} role="status">{message}</p>
    {failure && !deletion && <p className="feedback failure" role="alert">{failure}</p>}
    <ResourceFeedback resource={categories} label="Chargement des catégories" />
    {"data" in categories.state && categoryNames.length === 0 && <Empty>Aucune catégorie.</Empty>}
    <ResourceFeedback resource={products} label="Chargement du catalogue" />
    {visible && (visible.length === 0 ? <Empty>Aucun produit ne correspond aux filtres.</Empty> :
      <div className="panel internal-table-panel internal-table-wrap" role="region" aria-label="Tableau du catalogue" tabIndex={0}>
        <table className="internal-table" aria-label="Produits du catalogue">
          <thead><tr>
            <th scope="col">Titre</th><th scope="col">Catégorie</th><th scope="col">SKU</th>
            <th scope="col" className="internal-number">Prix</th>
            <th scope="col">Disponibilité</th><th scope="col">Statut</th>
            {canWrite && <th scope="col">Actions</th>}
          </tr></thead>
          <tbody>{visible.map((product) => <tr key={product.id}>
            <th scope="row">{product.title}</th><td>{product.category}</td><td><code>{product.sku ?? "—"}</code></td>
            <td className="internal-number">{product.price ? formatAmount(product.price.amount) : "—"}</td>
            <td><Stock availability={product.availability ?? (product.in_stock == null
              ? null : product.in_stock ? "available" : "out_of_stock")} /></td>
            <td><span className={`badge ${product.status === "active" ? "internal-active" : "neutral"}`}>
              {product.status === "active" ? "Actif" : "Inactif"}
            </span></td>
            {canWrite && <td><div className="row internal-row-actions">
              <button className="button" type="button" aria-label={`Modifier ${product.title}`}
                disabled={pending || products.updating} onClick={(event) => {
                  dialogTrigger.current = event.currentTarget;
                  setFailure(undefined);
                  setEditor({ product });
                }}>
                Modifier
              </button>
              <button className="button" type="button"
                aria-label={`${product.status === "active" ? "Archiver" : "Réactiver"} ${product.title}`}
                aria-disabled={pending || products.updating}
                onClick={() => {
                  if (!products.updating) void changeStatus(product, product.status === "active" ? "archive" : "restore");
                }}>
                {product.status === "active" ? "Archiver" : "Réactiver"}
              </button>
              <button className="button" type="button" aria-label={`Supprimer ${product.title}`}
                disabled={pending || products.updating} onClick={(event) => {
                  dialogTrigger.current = event.currentTarget;
                  setFailure(undefined);
                  setDeletion(product);
                }}>
                Supprimer
              </button>
            </div></td>}
          </tr>)}</tbody>
        </table>
      </div>)}
    {items?.length === 50 && <p className="muted">Les résultats sont limités à 50 produits. Affinez la recherche.</p>}
    {canWrite && deletion && <Dialog title="Supprimer le produit" onDismiss={() => {
      if (!pending) { setDeletion(undefined); setFailure(undefined); }
    }}>
      <p>Supprimer définitivement « {deletion.title} » du catalogue ?</p>
      {failure && <p className="feedback failure" role="alert">{failure}</p>}
      <div className="row internal-dialog-actions">
        <button className="button" type="button" data-initial-focus aria-disabled={pending}
          onClick={() => { if (!pending) { setDeletion(undefined); setFailure(undefined); } }}>Annuler</button>
        <button className="button primary" type="button" aria-disabled={pending}
          onClick={() => void changeStatus(deletion, "delete")}>{pending ? "Suppression…" : "Supprimer"}</button>
      </div>
    </Dialog>}
    {canWrite && editor && <ProductForm token={token} product={editor.product} categories={categoryNames}
      onClose={() => setEditor(undefined)} onSaved={(saved) => {
        setEditor(undefined);
        setMessage(saved);
        products.refresh();
      }} />}
  </>;
}
