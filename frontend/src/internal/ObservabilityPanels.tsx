import { useId, useRef, useState } from "react";
import { Empty } from "../components/Feedback";
import type { Hub, ServiceHealth } from "./api";
import { DASHBOARD_LINKS } from "./observability-links";
import type { SparkMeasurement } from "./stream";

const MAX_POINTS = 60;
const number = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });

/** Mémorise les mesures reçues depuis l'ouverture de l'onglet : dashboard-api n'expose pas d'historique. */
export function useSparkHistory(measurement?: SparkMeasurement) {
  const [points, setPoints] = useState<{ at: number; lag: number | null; rate: number | null }[]>([]);
  const last = useRef<number | undefined>(undefined);
  if (measurement && last.current !== measurement.receivedAt) {
    last.current = measurement.receivedAt;
    const { kafka_lag: lag = null, input_rows_per_second: rate = null } = measurement.progress;
    if (lag !== null || rate !== null) setPoints((previous) => [...previous, { at: measurement.receivedAt, lag, rate }].slice(-MAX_POINTS));
  }
  return points;
}

function Sparkline({ values, label }: { values: (number | null)[]; label: string }) {
  const known = values.filter((value): value is number => value !== null);
  if (known.length < 2) return <p className="muted">Pas assez de mesures pour tracer une courbe.</p>;
  const max = Math.max(...known, 1);
  const step = 100 / (values.length - 1);
  const line = values.map((value, index) => value === null ? null : `${(index * step).toFixed(1)},${(30 - (value / max) * 28).toFixed(1)}`)
    .filter(Boolean).join(" ");
  return <svg className="sparkline" viewBox="0 0 100 32" preserveAspectRatio="none" role="img"
    aria-label={`${label} : de ${number.format(Math.min(...known))} à ${number.format(max)}`}>
    <polyline points={line} vectorEffect="non-scaling-stroke" />
  </svg>;
}

export function SparkTrend({ measurement }: { measurement?: SparkMeasurement }) {
  const title = useId();
  const points = useSparkHistory(measurement);
  return <section className="stack compact" aria-labelledby={title}>
    <h3 id={title}>Tendance Kafka et Spark</h3>
    <p className="muted">Source : flux <code>/v1/dashboard/stream</code> (lag Kafka, débit Spark)</p>
    {points.length === 0 ? <Empty>Aucune mesure reçue pour l’instant. Le flux Spark demande le profil Docker de streaming.</Empty> : <>
      <p className="muted">{points.length} mesure{points.length > 1 ? "s" : ""} depuis l’ouverture de l’onglet ; l’API n’expose pas d’historique plus ancien.</p>
      <div className="internal-trends">
        <figure className="panel"><figcaption>Lag Kafka</figcaption>
          <Sparkline values={points.map((point) => point.lag)} label="Lag Kafka" /></figure>
        <figure className="panel"><figcaption>Débit d’entrée (lignes/s)</figcaption>
          <Sparkline values={points.map((point) => point.rate)} label="Débit d’entrée" /></figure>
      </div>
    </>}
  </section>;
}

export function HubSaturation({ hubs }: { hubs?: Hub[] }) {
  const title = useId();
  const measured = hubs?.filter((hub) => hub.live) ?? [];
  return <section className="stack compact" aria-labelledby={title}>
    <h3 id={title}>Saturation des hubs</h3>
    <p className="muted">Source : flux <code>/v1/dashboard/stream</code> (mesures de hubs en direct)</p>
    {measured.length === 0 ? <Empty>Aucune mesure temps réel de hub reçue pour l’instant.</Empty>
      : <ul className="plain-list internal-hub-bars">{measured.map((hub) => {
        const live = hub.live!;
        const fill = Math.min(100, Math.max(0, live.occupancy_percent));
        return <li key={hub.hub_id}>
          <div className="row">
            <strong>{hub.hub_id}</strong>
            <span className="muted">{number.format(live.occupancy_percent)} % · {live.occupied} / {live.capacity}</span>
            {live.saturated && <span className="badge critical">Saturé</span>}
          </div>
          <span className="internal-bar" aria-hidden="true" data-saturated={live.saturated}>
            <span style={{ inlineSize: `${fill}%` }} />
          </span>
        </li>;
      })}</ul>}
  </section>;
}

export function ServiceSummary({ items }: { items: ServiceHealth[] }) {
  if (items.length === 0) return null;
  const count = (status: ServiceHealth["status"]) => items.filter((item) => item.status === status).length;
  return <p className="row" aria-label="Synthèse de la santé des services">
    <span className="badge ok">{count("ok")} opérationnel{count("ok") > 1 ? "s" : ""}</span>
    <span className="badge warn">{count("degraded")} dégradé{count("degraded") > 1 ? "s" : ""}</span>
    <span className="badge critical">{count("down")} indisponible{count("down") > 1 ? "s" : ""}</span>
  </p>;
}

export function SagaNotice() {
  const title = useId();
  const saga = DASHBOARD_LINKS.find((link) => link.href.includes("market-saga-passerelle"));
  return <section className="stack compact" aria-labelledby={title}>
    <h3 id={title}>Saga et passerelle</h3>
    <Empty>dashboard-api n’expose pas l’état de la saga.{" "}
      {saga && <a className="text-link" href={saga.href} target="_blank" rel="noopener noreferrer">
        Ouvrir le tableau Grafana<span className="visually-hidden"> (nouvel onglet)</span></a>}</Empty>
  </section>;
}
