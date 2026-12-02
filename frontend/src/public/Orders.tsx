import { useState } from "react";
import { HttpError } from "../api/client";
import { formatAmount, formatDate } from "../api/format";
import { getOrder, getOrders, getShipments, type Order, type Shipment } from "../api/orders";
import { useResource } from "../app/resource";
import { Empty, Failure, Loading } from "../components/Feedback";

const PAGE_SIZE = 20;
const orderLabels: Record<Order["status"], string> = {
  PENDING: "En attente", CONFIRMED: "Confirmée", CANCELLED: "Annulée",
};

interface ProtectedRead {
  token: string;
  onExpired: () => void;
}

function useProtectedResource<T>(key: string, load: (signal: AbortSignal) => Promise<T>, onExpired: () => void) {
  return useResource(key, async (signal) => {
    try {
      return await load(signal);
    } catch (error) {
      if (!signal.aborted && error instanceof HttpError && error.status === 401) onExpired();
      throw error;
    }
  });
}

export function Orders({ token, onExpired }: ProtectedRead) {
  const [offset, setOffset] = useState(0);
  const { state, refresh } = useProtectedResource(JSON.stringify([token, offset]), (signal) =>
    getOrders(token, PAGE_SIZE, offset, signal), onExpired);

  return <section className="stack">
    <div className="section-heading">
      <h1>Mes commandes</h1>
      <button className="button" type="button" onClick={refresh}>Actualiser</button>
    </div>
    {state.kind === "loading" && <Loading label="Chargement des commandes" />}
    {state.kind === "error" && <Failure error={state.error} retry={refresh} />}
    {state.kind === "stale" && <Failure error={state.error} retry={refresh} stale />}
    {"data" in state && (state.data.items.length ? <ul className="panel plain-list order-list">
      {state.data.items.map((order) => <li key={order.id}>
        <div className="stack compact">
          <a className="text-link" href={`#/commandes/${encodeURIComponent(order.id)}`}>Commande {order.id}</a>
          <time className="muted" dateTime={order.created_at}>{formatDate(order.created_at)}</time>
        </div>
        <div className="row"><OrderStatus order={order} /><strong className="amount">{formatAmount(order.total_gbp)}</strong></div>
      </li>)}
    </ul> : <Empty>
      <p>{offset === 0 ? "Vous n’avez pas encore de commande." : "Aucune commande sur cette page."}</p>
      {offset === 0 && <a className="text-link" href="#/">Parcourir le catalogue</a>}
    </Empty>)}
    {(offset > 0 || ("data" in state && offset + PAGE_SIZE < state.data.total)) &&
      <nav className="row" aria-label="Pagination des commandes">
        <button className="button" type="button" disabled={offset === 0}
          onClick={() => setOffset(offset - PAGE_SIZE)}>Précédent</button>
        <span>Page {offset / PAGE_SIZE + 1}</span>
        <button className="button" type="button" disabled={!("data" in state && offset + PAGE_SIZE < state.data.total)}
          onClick={() => setOffset(offset + PAGE_SIZE)}>Suivant</button>
      </nav>}
  </section>;
}

export function OrderPage({ id, token, back, onExpired }: ProtectedRead & { id: string; back: string }) {
  const key = JSON.stringify([token, id]);
  const order = useProtectedResource(key, (signal) => getOrder(id, token, signal), onExpired);
  const shipments = useProtectedResource(key, (signal) => getShipments(id, token, signal), onExpired);

  return <div className="stack">
    <a className="text-link" href={back}>{back === "#/commandes" ? "Retour à mes commandes" : "Retour au catalogue"}</a>
    <div className="section-heading">
      <h1>Suivi de commande</h1>
      <button className="button" type="button" onClick={() => { order.refresh(); shipments.refresh(); }}>Actualiser</button>
    </div>
    {order.state.kind === "loading" && <Loading label="Chargement de la commande" />}
    {order.state.kind === "error" && <Failure error={order.state.error} retry={order.refresh} />}
    {order.state.kind === "stale" && <Failure error={order.state.error} retry={order.refresh} stale />}
    {"data" in order.state && <div className="split">
      <OrderSummary order={order.state.data} />
      <section className="panel stack" aria-labelledby="tracking-title">
        <h2 id="tracking-title">Expéditions</h2>
        {shipments.state.kind === "loading" && <Loading label="Chargement du suivi" />}
        {shipments.state.kind === "error" && <Failure error={shipments.state.error} retry={shipments.refresh} />}
        {shipments.state.kind === "stale" && <Failure error={shipments.state.error} retry={shipments.refresh} stale />}
        {"data" in shipments.state && (shipments.state.data.length ? <ul className="plain-list shipment-list">
          {shipments.state.data.map((shipment) => <li key={shipment.id}><Timeline shipment={shipment} /></li>)}
        </ul> : <Empty>Aucune expédition pour cette commande.</Empty>)}
      </section>
    </div>}
  </div>;
}

function OrderStatus({ order }: { order: Order }) {
  const tone = { CONFIRMED: "ok", PENDING: "warn", CANCELLED: "critical" }[order.status];
  return <span className={`badge ${tone}`}>{orderLabels[order.status]}</span>;
}

function OrderSummary({ order }: { order: Order }) {
  return <section className="panel stack">
    <div className="stack compact">
      <h2>Commande {order.id}</h2>
      <time className="muted" dateTime={order.created_at}>{formatDate(order.created_at)}</time>
      <div className="row"><OrderStatus order={order} /></div>
    </div>
    <dl className="details">
      {order.lines.map(({ sku, quantity }) => <div key={sku}><dt>{sku}</dt><dd>Quantité {quantity}</dd></div>)}
      <div><dt>Total</dt><dd className="amount">{formatAmount(order.total_gbp)}</dd></div>
    </dl>
    {order.status === "CANCELLED" && <a className="text-link" href="#/panier">Retour au panier</a>}
  </section>;
}

const shipmentLabels: Record<Shipment["status"], string> = {
  CREATED: "Créée",
  PICKING: "Prélèvement en cours",
  PACKED: "Emballée",
  HANDED_TO_CARRIER: "Remise au transporteur",
  IN_TRANSIT: "En transit",
  AT_HUB: "Arrivée au hub",
  OUT_FOR_DELIVERY: "En cours de livraison",
  DELIVERED: "Livrée",
  FAILED_ATTEMPT: "Tentative de livraison échouée",
  RETURNED: "Retournée",
};

const progress: Record<Shipment["status"], number | null> = {
  CREATED: 0, PICKING: 0, PACKED: 0, HANDED_TO_CARRIER: 1, IN_TRANSIT: 1, AT_HUB: 1,
  OUT_FOR_DELIVERY: 2, DELIVERED: 3, FAILED_ATTEMPT: 2, RETURNED: null,
};
const steps = ["Préparation", "Acheminement", "Livraison", "Livrée"];

function Timeline({ shipment }: { shipment: Shipment }) {
  const current = progress[shipment.status];
  const tone = shipment.status === "DELIVERED" ? "ok"
    : shipment.status === "FAILED_ATTEMPT" || shipment.status === "RETURNED" ? "critical" : "neutral";

  return <section className="stack compact">
    <h3>Expédition {shipment.id}</h3>
    <div className="row"><span className={`badge ${tone}`}>{shipmentLabels[shipment.status]}</span></div>
    {shipment.hub_id && <p className="muted">Hub {shipment.hub_id}</p>}
    {current !== null && <ol className="timeline" aria-label="Étapes de livraison">
      {steps.map((label, index) => <li key={label} aria-current={index === current ? "step" : undefined}
        data-progress={index < current ? "done" : index === current ? "current" : "waiting"}>
        {label}
        <span className="visually-hidden">{index < current ? " (terminée)" : index > current ? " (à venir)" : ""}</span>
      </li>)}
    </ol>}
  </section>;
}
