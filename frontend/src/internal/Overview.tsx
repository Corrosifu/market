import { useEffect, useId, useState } from "react";
import { formatAmount, formatDate } from "../api/format";
import { useAnnounce, useAnnouncement } from "../app/announcements";
import { useResource } from "../app/resource";
import { Empty, Loading } from "../components/Feedback";
import { dashboard, type Alert, type HourlyOrders, type Overview, type StreamEvent } from "./api";
import { DashboardFailure } from "./DashboardFailure";

const number = new Intl.NumberFormat("fr-FR");
const percent = new Intl.NumberFormat("fr-FR", { style: "percent", maximumFractionDigits: 1 });
const hourLabel = new Intl.DateTimeFormat("fr-FR", { hour: "2-digit", minute: "2-digit", timeZone: "UTC" });
const severity = {
  critical: { tone: "critical", label: "Critique" },
  warning: { tone: "warn", label: "Attention" },
  info: { tone: "neutral", label: "Information" },
};

function Indicators({ data }: { data: Overview }) {
  const indicators = [
    { label: "Commandes du jour", value: number.format(data.orders_today),
      explanation: "Commandes confirmées depuis minuit UTC." },
    { label: "Chiffre d’affaires", value: formatAmount(data.revenue_gbp),
      explanation: "Montant total des commandes confirmées." },
    { label: "Panier moyen", value: formatAmount(data.average_basket_gbp),
      explanation: "Chiffre d’affaires divisé par le nombre total de commandes confirmées." },
    { label: "Taux de rupture", value: percent.format(data.out_of_stock_rate_percent / 100),
      explanation: "Part des références de l’inventaire sans aucune unité disponible." },
  ];

  return <section className="internal-kpis" aria-label="Indicateurs clés">
    {indicators.map(({ label, value, explanation }) => <details key={label} className="internal-kpi">
      <summary><span className="muted">{label}</span>{" "}<strong>{value}</strong></summary>
      <p className="muted">{explanation}</p>
    </details>)}
  </section>;
}

function HourlyChart({ hourly }: { hourly: HourlyOrders[] }) {
  const title = useId();
  const maximum = Math.max(1, ...hourly.map(({ orders }) => orders));
  return <section className="panel stack compact" aria-labelledby={title}>
    <h3 id={title}>Commandes par heure (heure UTC)</h3>
    {hourly.length === 0 ? <Empty>Aucun volume horaire disponible.</Empty> :
      <ul className="plain-list internal-chart">
        {hourly.map(({ hour, orders }) => <li key={hour}>
          <span className="internal-number">{number.format(orders)}</span>
          <span className="internal-column" aria-hidden="true">
            <span style={{ blockSize: `${100 * orders / maximum}%` }} />
          </span>
          <time dateTime={hour} className="muted">{hourLabel.format(new Date(hour))}</time>
        </li>)}
      </ul>}
  </section>;
}

type StockLink = { href: string; open: () => void };
const visibleStockLimit = 10;

function StockTension({ items, salesWindowHours, stockLink }: {
  items: Overview["stock_tension"];
  salesWindowHours: number;
  stockLink?: StockLink;
}) {
  const title = useId();
  const table = useId();
  const [expanded, setExpanded] = useState(false);
  const hasOverflow = items.length > visibleStockLimit;
  const visible = expanded ? items : items.slice(0, visibleStockLimit);
  return <section className="panel stack compact internal-stock-tension" aria-labelledby={title}>
    <h3 id={title}>Produits en tension</h3>
    <p className="muted">ventes des {number.format(salesWindowHours)} dernières heures (hypothèse)</p>
    {hasOverflow && <div className="row">
      {!expanded && <p className="muted">
        {number.format(visibleStockLimit)} sur {number.format(items.length)} produits en tension
      </p>}
      <button className="button" type="button" aria-controls={table} aria-expanded={expanded}
        onClick={() => setExpanded((value) => !value)}>
        {expanded ? "Réduire la liste" : "Tout afficher"}
      </button>
    </div>}
    {items.length === 0 ? <Empty>Aucun produit en tension.</Empty> :
      <div className="internal-table-wrap" role="region" aria-label="Tableau des produits en tension" tabIndex={0}>
        <table id={table} className="internal-table" aria-labelledby={title}>
          <thead><tr>
            <th scope="col">Produit</th>
            <th scope="col" className="internal-number">Stock</th>
            <th scope="col" className="internal-number">Vente / h</th>
            <th scope="col" className="internal-number">Rupture estimée</th>
          </tr></thead>
          <tbody>{visible.map((item) => <tr key={item.sku}>
            <th scope="row">
              <strong>{item.title}</strong>
              <div className="muted">{item.sku}</div>
              <span className={`badge ${item.level === "critical" ? "critical" : "warn"}`}>
                {item.level === "critical" ? "Critique" : "En tension"}
              </span>
            </th>
            <td className="internal-number">{number.format(item.available)}</td>
            <td className="internal-number">{number.format(item.units_per_hour)}</td>
            <td className="internal-number">
              {item.hours_to_stockout === null ? "—" : <>dans {number.format(item.hours_to_stockout)} h</>}
            </td>
          </tr>)}</tbody>
        </table>
      </div>}
    {stockLink && <div>
      <a className="text-link" href={stockLink.href} onClick={(event) => {
        event.preventDefault();
        stockLink.open();
      }}>Voir tout le stock</a>
    </div>}
  </section>;
}

const visibleAlertLimit = 8;
const alertCategory = {
  hub_saturation: "saturation",
  payment: "paiement",
  spike: "pic",
  delay: "retards",
  stock: "stock",
} satisfies Record<Alert["kind"], string>;

function alertPriority(alert: Alert) {
  if (alert.kind === "hub_saturation") return 0;
  return alert.severity === "critical" ? 1 : 2;
}

function Alerts({ items }: { items: Alert[] }) {
  const title = useId();
  const list = useId();
  const announce = useAnnounce();
  const [expanded, setExpanded] = useState(false);
  const ordered = [...items].sort((a, b) => alertPriority(a) - alertPriority(b));
  const remaining = ordered.slice(visibleAlertLimit);
  const hasOverflow = remaining.length > 0;
  const visible = expanded ? ordered : ordered.slice(0, visibleAlertLimit);
  const summary = Object.entries(alertCategory).flatMap(([kind, label]) => {
    const count = remaining.filter((alert) => alert.kind === kind).length;
    return count ? [`${label} : ${number.format(count)}`] : [];
  }).join(", ");

  useEffect(() => {
    if (expanded && !hasOverflow) {
      setExpanded(false);
      announce("Liste des alertes repliée.");
    }
  }, [announce, expanded, hasOverflow]);

  function toggleList() {
    setExpanded(!expanded);
    announce(expanded ? "Liste des alertes repliée." : "Liste des alertes dépliée.");
  }

  return <section className="panel stack compact" aria-labelledby={title}>
    <h3 id={title}>Alertes</h3>
    {items.length === 0 ? <Empty>Aucune alerte.</Empty> :
      <ul id={list} className="plain-list internal-feed">
        {visible.map((alert) => <li key={JSON.stringify([alert.kind, alert.since, alert.message])}>
          <div className="row">
            <span className={`badge ${severity[alert.severity].tone}`}>{severity[alert.severity].label}</span>
            <time className="muted" dateTime={alert.since}>{formatDate(alert.since)}</time>
          </div>
          <p>{alert.message}</p>
        </li>)}
      </ul>}
    {hasOverflow && <div className="row">
      {!expanded && <p className="muted">
        + {number.format(remaining.length)} {remaining.length === 1 ? "autre alerte" : "autres alertes"}
        {" ("}{summary}{")"}
      </p>}
      <button className="button" type="button" aria-controls={list} aria-expanded={expanded}
        onClick={toggleList}>
        {expanded ? "Réduire la liste" : "Tout afficher"}
      </button>
    </div>}
  </section>;
}

export function OverviewTab({ token, liveEvent, stockLink }: {
  token: string;
  liveEvent?: StreamEvent;
  stockLink?: StockLink;
}) {
  const { state, refresh, updating } = useResource("overview", (signal) => dashboard.overview({ token, signal }), "overview");
  const liveCount = liveEvent?.alerts.length;
  useAnnouncement(liveCount === undefined ? undefined
    : liveCount === 0 ? "Aucune alerte en cours." : `Alertes en cours · ${number.format(liveCount)}.`);

  const alertsBlock = (liveEvent || "data" in state) && <Alerts items={liveEvent?.alerts ?? ("data" in state ? state.data.alerts : [])} />;

  return <>
    {state.kind === "loading" && <Loading label="Chargement des indicateurs" />}
    {(state.kind === "error" || state.kind === "stale") &&
      <DashboardFailure error={state.error} retry={refresh} stale={state.kind === "stale"} />}
    {"data" in state && <>
      <Indicators data={state.data} />
      <div className="row">
        <button className="button" type="button" disabled={updating} onClick={refresh}>Actualiser les indicateurs</button>
        <span className="muted">Âge des données : {number.format(Math.round(state.data.data_age_seconds))} s</span>
        {updating && <span className="muted" role="status">Actualisation…</span>}
      </div>
      {alertsBlock}
      <div className="split">
        <HourlyChart hourly={state.data.hourly} />
        <StockTension items={state.data.stock_tension} salesWindowHours={state.data.sales_window_hours}
          stockLink={stockLink} />
      </div>
    </>}
    {!("data" in state) && alertsBlock}
  </>;
}
