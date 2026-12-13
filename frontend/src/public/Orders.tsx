import { useEffect, useState } from "react";
import { HttpError } from "../api/client";
import { formatAmount, formatDate } from "../api/format";
import { getOrder, getOrders, getShipment, getShipments, type Order, type Shipment, type ShipmentDetail } from "../api/orders";
import { useResource } from "../app/resource";
import { DeliveryPromise } from "../components/DeliveryPromise";
import { Empty, Failure, Loading } from "../components/Feedback";

const PAGE_SIZE = 20;
const LIVE_INTERVAL_MS = 5000;
const FINAL_STATUSES: Shipment["status"][] = ["DELIVERED", "RETURNED"];
const orderLabels: Record<Order["status"], string> = {
  PENDING: "En attente", CONFIRMED: "Confirmée", CANCELLED: "Annulée",
};

interface ProtectedRead {
  token: string;
  onExpired: () => void;
}

function useProtectedResource<T>(
  key: string, load: (signal: AbortSignal) => Promise<T>, onExpired: () => void, retainWithin?: string,
) {
  return useResource(key, async (signal) => {
    try {
      return await load(signal);
    } catch (error) {
      if (!signal.aborted && error instanceof HttpError && error.status === 401) onExpired();
      throw error;
    }
  }, retainWithin);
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
  const [detailRevision, setDetailRevision] = useState(0);
  const key = JSON.stringify([token, id]);
  const order = useProtectedResource(key, (signal) => getOrder(id, token, signal), onExpired);
  const shipments = useProtectedResource(key, (signal) => getShipments(id, token, signal), onExpired);
  const shipmentData = "data" in shipments.state ? shipments.state.data : undefined;
  const orderData = "data" in order.state ? order.state.data : undefined;
  const finished = orderData?.status === "CANCELLED"
    || (shipmentData !== undefined && shipmentData.length > 0 && shipmentData.every(({ status }) => FINAL_STATUSES.includes(status)));
  const live = orderData !== undefined && !finished;
  const updatedAt = useUpdatedAt(shipmentData ?? orderData);

  function refreshTracking() {
    order.refresh();
    shipments.refresh();
    setDetailRevision((revision) => revision + 1);
  }

  useEffect(() => {
    if (!live) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "hidden") return;
      refreshTracking();
    }, LIVE_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [live]);

  return <div className="stack">
    <a className="text-link" href={back}>{back === "#/commandes" ? "Retour à mes commandes" : "Retour au catalogue"}</a>
    <div className="section-heading">
      <h1>Suivi de commande</h1>
      <button className="button" type="button" onClick={refreshTracking}>Actualiser</button>
    </div>
    {live && <LiveIndicator updatedAt={updatedAt} />}
    {orderData && finished && <p className="muted">Suivi terminé : plus d’actualisation automatique.</p>}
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
        {shipmentData && (shipmentData.length ? <ul className="plain-list shipment-list">
          {shipmentData.map((shipment, index) => <li key={shipment.id}>
            <Timeline shipment={shipment} index={index + 1} total={shipmentData.length}
              token={token} onExpired={onExpired} detailRevision={detailRevision} />
          </li>)}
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
      {order.lines.map(({ sku, quantity, title }) => <div key={sku}><dt>{title ?? "Article"}</dt><dd>Quantité {quantity}</dd></div>)}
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

function useUpdatedAt(data: unknown) {
  const [at, setAt] = useState<number>();
  useEffect(() => { if (data !== undefined) setAt(Date.now()); }, [data]);
  return at;
}

function LiveIndicator({ updatedAt }: { updatedAt?: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const age = updatedAt === undefined ? undefined : Math.max(0, Math.round((now - updatedAt) / 1000));
  return <p className="muted live-indicator">
    <span className="badge ok">En direct</span>{" "}
    {age === undefined ? "En attente de la première mesure" : `Donnée de ${age} s`}
  </p>;
}

function ShipmentHistory({ events }: { events: ShipmentDetail["history"] }) {
  return events.length ? <ol className="plain-list shipment-history">
    {events.map(({ status, occurred_at }, index) => <li key={`${status}-${occurred_at}-${index}`}>
      <time className="muted" dateTime={occurred_at}>{formatDate(occurred_at)}</time>{" "}
      <span>{shipmentLabels[status]}</span>
    </li>)}
  </ol> : <Empty>Aucun événement enregistré.</Empty>;
}

function Timeline({ shipment, index, total, token, onExpired, detailRevision }: ProtectedRead & {
  shipment: Shipment; index: number; total: number; detailRevision: number;
}) {
  const [open, setOpen] = useState(false);
  const detail = useProtectedResource(JSON.stringify([token, shipment.id, detailRevision]),
    (signal) => getShipment(shipment.id, token, signal),
    onExpired, JSON.stringify([token, shipment.id]));
  const detailData = "data" in detail.state ? detail.state.data : undefined;
  const current = progress[shipment.status];
  const tone = shipment.status === "DELIVERED" ? "ok"
    : shipment.status === "FAILED_ATTEMPT" || shipment.status === "RETURNED" ? "critical" : "neutral";

  return <section className="stack compact">
    <h3>Colis {index} sur {total}</h3>
    <p className="muted">Expédition n° {shipment.id.slice(0, 8)}</p>
    <div className="row"><span className={`badge ${tone}`}>{shipmentLabels[shipment.status]}</span></div>
    {shipment.hub_id && <p className="muted">Hub {shipment.hub_id}</p>}
    {current !== null && <ol className="timeline" aria-label="Étapes de livraison">
      {steps.map((label, index) => <li key={label} aria-current={index === current ? "step" : undefined}
        data-progress={index < current ? "done" : index === current ? "current" : "waiting"}>
        {label}
        <span className="visually-hidden">{index < current ? " (terminée)" : index > current ? " (à venir)" : ""}</span>
      </li>)}
    </ol>}
    {detail.state.kind === "loading" && <Loading label="Chargement du détail du colis" />}
    {detail.state.kind === "error" && <Failure error={detail.state.error} retry={detail.refresh} />}
    {detail.state.kind === "stale" && <Failure error={detail.state.error} retry={detail.refresh} stale />}
    {detailData && <DeliveryPromise promises={detailData.promises} basisLabel={detailData.basis_label} />}
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Historique du colis</summary>
      {open && detailData && <ShipmentHistory events={detailData.history} />}
    </details>
  </section>;
}
