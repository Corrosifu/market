import { useId, useState } from "react";
import { formatAmount, formatDate } from "../api/format";
import { useAnnounce, useAnnouncement } from "../app/announcements";
import { useResource } from "../app/resource";
import { Empty, Loading } from "../components/Feedback";
import { dashboard, type OrderItem } from "./api";
import { DashboardFailure } from "./DashboardFailure";

const pageSize = 20;
const statusTone = { PENDING: "warn", CONFIRMED: "ok", CANCELLED: "neutral" };

function formatSubtotal(unitPrice: string, quantity: number) {
  const cents = BigInt(unitPrice.replace(".", "")) * BigInt(quantity);
  const digits = cents.toString().padStart(3, "0");
  return formatAmount(`${digits.slice(0, -2)}.${digits.slice(-2)}`);
}

function OrderDetails({ order }: { order: OrderItem }) {
  return <table className="internal-table">
    <caption className="visually-hidden">Articles de la commande {order.id}</caption>
    <thead><tr>
      <th scope="col">Produit</th>
      <th scope="col">SKU</th>
      <th scope="col" className="internal-number">Quantité</th>
      <th scope="col" className="internal-number">Prix unitaire</th>
      <th scope="col" className="internal-number">Sous-total</th>
    </tr></thead>
    <tbody>{order.lines.map(({ sku, title, quantity, unit_price_gbp: price }, index) => <tr key={`${sku}:${index}`}>
      <td>{title}</td>
      <td><code>{sku}</code></td>
      <td className="internal-number">{quantity}</td>
      <td className="internal-number">{price === null ? "—" : formatAmount(price)}</td>
      <td className="internal-number">{price === null ? "—" : formatSubtotal(price, quantity)}</td>
    </tr>)}</tbody>
  </table>;
}

function OrderRow({ order }: { order: OrderItem }) {
  const [expanded, setExpanded] = useState(false);
  const detailsId = useId();
  const announce = useAnnounce();
  const reference = order.id.slice(0, 8);
  const titles = order.lines.map((line) => line.title).join(", ");
  const count = `${order.items_count} ${order.items_count === 1 ? "article" : "articles"}`;
  const summary = titles ? `${count} · ${titles}` : count;

  async function copyReference() {
    try {
      await navigator.clipboard.writeText(order.id);
      announce("Référence copiée.");
    } catch {
      announce("Impossible de copier la référence.");
    }
  }

  return <>
    <tr>
      <td><div className="row">
        <code title={order.id}>{reference}</code>
        <button className="button" type="button" onClick={copyReference}
          aria-label={`Copier la référence ${reference}`}>Copier</button>
      </div></td>
      <td><code>{order.customer_ref}</code></td>
      <td><span className="internal-order-summary" title={summary}>{summary}</span></td>
      <td className="internal-number">{formatAmount(order.total_gbp)}</td>
      <td><span className={`badge ${statusTone[order.status]}`}>{order.status_label}</span></td>
      <td><time dateTime={order.created_at}>{formatDate(order.created_at)}</time></td>
      <td><button className="button" type="button" aria-expanded={expanded} aria-controls={detailsId}
        onClick={() => setExpanded(!expanded)}>Détail</button></td>
    </tr>
    <tr id={detailsId} hidden={!expanded} className="internal-order-details">
      <td colSpan={7}>{expanded && <OrderDetails order={order} />}</td>
    </tr>
  </>;
}

function OrdersTable({ orders }: { orders: OrderItem[] }) {
  return <div className="panel internal-table-panel internal-table-wrap" role="region"
    aria-label="Tableau des commandes" tabIndex={0}>
    <table className="internal-table">
      <caption className="visually-hidden">Commandes</caption>
      <thead><tr>
        <th scope="col">Référence</th>
        <th scope="col">Client</th>
        <th scope="col">Articles</th>
        <th scope="col" className="internal-number">Montant</th>
        <th scope="col">Statut</th>
        <th scope="col">Date</th>
        <th scope="col"><span className="visually-hidden">Actions</span></th>
      </tr></thead>
      <tbody>{orders.map((order) => <OrderRow key={order.id} order={order} />)}</tbody>
    </table>
  </div>;
}

export function OrdersTab({ token }: { token: string }) {
  const [offset, setOffset] = useState(0);
  const { state, refresh, updating } = useResource(
    `orders:${offset}`,
    async (signal) => ({ ...await dashboard.orders({ token, signal }, pageSize, offset), offset }),
    "orders",
  );
  const page = "data" in state ? state.data : undefined;
  const totalPages = page && Math.ceil(page.total / pageSize);
  const shownOffset = page?.offset ?? offset;
  const pageLabel = totalPages && shownOffset / pageSize < totalPages
    ? `Page ${shownOffset / pageSize + 1} sur ${totalPages}` : undefined;
  useAnnouncement(pageLabel);

  function navigate(next: number) {
    if (next === offset) refresh();
    else setOffset(next);
  }

  return <>
    {state.kind === "loading" && <Loading label="Chargement des commandes" />}
    {(state.kind === "error" || state.kind === "stale") &&
      <DashboardFailure error={state.error} retry={refresh} stale={state.kind === "stale"} />}
    {page && <div className="row">
      <button className="button" type="button" disabled={updating} onClick={refresh}>Actualiser</button>
    </div>}
    {page && (page.items.length ? <OrdersTable orders={page.items} /> :
      <Empty>{page.offset > 0 ? "Aucune commande sur cette page." : "Aucune commande."}</Empty>)}
    {(page || offset > 0) && <nav aria-label="Pagination des commandes" className="row">
      <button className="button" type="button" disabled={updating || shownOffset === 0}
        onClick={() => navigate(Math.max(shownOffset - pageSize, 0))}>Page précédente</button>
      <button className="button" type="button" disabled={updating || !page || shownOffset + pageSize >= page.total}
        onClick={() => navigate(shownOffset + pageSize)}>Page suivante</button>
      {updating ? <span className="muted" role="status">
        {shownOffset === offset ? "Actualisation…" : "Chargement de la page…"}
      </span>
        : <span className="muted">{pageLabel}</span>}
    </nav>}
  </>;
}
