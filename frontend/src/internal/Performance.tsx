import { useEffect, useId, useState } from "react";
import { useResource } from "../app/resource";
import { Empty } from "../components/Feedback";
import { dashboard, type MetricChart, type MetricKpi, type MetricUnit, type MetricWindow, type ServiceMetrics } from "./api";
import { ResourceFeedback } from "./ResourceFeedback";

export const REFRESH_MS = 10_000;
const WINDOWS: { value: MetricWindow; label: string; minutes: number }[] = [
  { value: "15m", label: "15 min", minutes: 15 },
  { value: "30m", label: "30 min", minutes: 30 },
  { value: "1h", label: "1 h", minutes: 60 },
  { value: "3h", label: "3 h", minutes: 180 },
];
const GROUPS: { key: MetricKpi["group"]; title: string }[] = [
  { key: "throughput", title: "Débit" },
  { key: "latency", title: "Latence" },
  { key: "transfer", title: "Santé du transfert" },
];
const number = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });
const precise = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 2 });
const clock = new Intl.DateTimeFormat("fr-FR", { hour: "2-digit", minute: "2-digit" });

export function formatMetric(value: number | null, unit: MetricUnit): string {
  if (value === null) return "–";
  switch (unit) {
    case "per_second": return `${precise.format(value)} /s`;
    case "ms": return value >= 1000 ? `${precise.format(value / 1000)} s` : `${number.format(value)} ms`;
    case "seconds": return `${number.format(value)} s`;
    case "percent": return `${precise.format(value)} %`;
    case "messages": return `${number.format(value)} msg`;
  }
}

const badges: Record<MetricKpi["status"], { tone: string; text: string }> = {
  ok: { tone: "ok", text: "Objectif tenu" },
  exceeded: { tone: "critical", text: "Objectif dépassé" },
  tracked: { tone: "neutral", text: "Suivi, sans seuil" },
  no_data: { tone: "neutral", text: "Pas de donnée" },
};

function KpiCard({ kpi }: { kpi: MetricKpi }) {
  const badge = badges[kpi.status];
  return <li className="panel performance-kpi" data-status={kpi.status}>
    <span className="performance-kpi-label">{kpi.label}</span>
    <strong className="performance-kpi-value">{formatMetric(kpi.value, kpi.unit)}</strong>
    <span className="muted">
      {kpi.objective !== null && <>objectif ≤ {formatMetric(kpi.objective, kpi.unit)} · </>}
      pic : {formatMetric(kpi.peak, kpi.unit)}
    </span>
    <span className={`badge ${badge.tone}`}>{badge.text}</span>
  </li>;
}

type Segment = [number, number][];

/** Coupe une série là où Prometheus n'a pas de valeur, pour ne pas relier deux mesures éloignées. */
function segments(points: [number, number][], step: number): Segment[] {
  const result: Segment[] = [];
  for (const point of points) {
    const current = result.at(-1);
    if (current && point[0] - current[current.length - 1][0] <= step * 1.5) current.push(point);
    else result.push([point]);
  }
  return result;
}

function Chart({ chart, end, minutes, step }: { chart: MetricChart; end: number; minutes: number; step: number }) {
  const title = useId();
  const start = end - minutes * 60;
  const values = chart.series.flatMap((series) => series.points.map(([, value]) => value));
  const max = Math.max(...values, chart.objective ?? 0, Number.MIN_VALUE);
  const x = (at: number) => ((at - start) / (end - start)) * 300;
  const y = (value: number) => 116 - (value / max) * 108;
  const hasData = values.length > 0;
  const summary = chart.series.map((series) => {
    const last = series.points.at(-1);
    return `${series.label} : ${last ? formatMetric(last[1], chart.unit) : "pas de donnée"}`;
  }).join(", ");
  return <figure className="panel performance-chart" aria-labelledby={title}>
    <figcaption id={title}><strong>{chart.title}</strong></figcaption>
    {!hasData ? <Empty>Pas de mesure sur la fenêtre.</Empty> : <>
      <span className="muted performance-axis">max {formatMetric(max, chart.unit)}</span>
      <svg viewBox="0 0 300 120" preserveAspectRatio="none" role="img" aria-label={`${chart.title}, dernière valeur. ${summary}`}>
        {chart.objective !== null && <line className="performance-objective" x1="0" x2="300"
          y1={y(chart.objective)} y2={y(chart.objective)} vectorEffect="non-scaling-stroke" />}
        {chart.series.map((series, index) => segments(series.points, step).map((segment) => segment.length === 1
          ? <circle key={`${series.key}-${segment[0][0]}`} className={`performance-series-${index}`}
            cx={x(segment[0][0])} cy={y(segment[0][1])} r="1.5" />
          : <polyline key={`${series.key}-${segment[0][0]}`} className={`performance-series-${index}`}
            points={segment.map(([at, value]) => `${x(at).toFixed(1)},${y(value).toFixed(1)}`).join(" ")}
            vectorEffect="non-scaling-stroke" />))}
      </svg>
      <span className="muted performance-axis row">
        <span>{clock.format(start * 1000)}</span><span>{clock.format(end * 1000)}</span>
      </span>
    </>}
    <ul className="plain-list row performance-legend">
      {chart.series.map((series, index) => <li key={series.key}>
        <span className={`performance-swatch performance-series-${index}`} aria-hidden="true" />{series.label}
      </li>)}
      {chart.objective !== null && <li>
        <span className="performance-swatch performance-objective" aria-hidden="true" />
        objectif {formatMetric(chart.objective, chart.unit)}
      </li>}
    </ul>
  </figure>;
}

function ServiceTable({ items, title }: { items: ServiceMetrics[]; title: string }) {
  return <div className="panel internal-table-panel internal-table-wrap" role="region" aria-labelledby={title} tabIndex={0}>
    <table className="internal-table" aria-labelledby={title}>
      <thead><tr>
        <th scope="col">Service</th><th scope="col">Cible Prometheus</th>
        <th scope="col" className="internal-number">Requêtes /s</th>
        <th scope="col" className="internal-number">p95</th>
        <th scope="col" className="internal-number">Erreurs</th>
      </tr></thead>
      <tbody>{items.map((item) => <tr key={item.service}>
        <th scope="row">{item.service}</th>
        <td>{item.instances_up === null ? <span className="badge neutral">Non suivi</span>
          : item.instances_up > 0 ? <span className="badge ok">Joignable</span>
            : <span className="badge critical">Injoignable</span>}</td>
        <td className="internal-number">{formatMetric(item.requests_per_second, "per_second")}</td>
        <td className="internal-number">{formatMetric(item.p95_ms, "ms")}</td>
        <td className="internal-number">{formatMetric(item.error_percent, "percent")}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

export function PerformancePanel({ token }: { token: string }) {
  const title = useId();
  const servicesTitle = useId();
  const selectId = useId();
  const [range, setRange] = useState<MetricWindow>("30m");
  const metrics = useResource(`metrics:${range}`, (signal) => dashboard.metrics({ token, signal }, range), "metrics");
  const { refresh } = metrics;
  useEffect(() => {
    const timer = setInterval(refresh, REFRESH_MS);
    return () => clearInterval(timer);
  }, [refresh]);
  const data = "data" in metrics.state ? metrics.state.data : undefined;
  const minutes = WINDOWS.find((option) => option.value === (data?.window ?? range))!.minutes;
  const end = data ? Math.max(...data.charts.flatMap((chart) => chart.series.flatMap((s) => s.points.map(([at]) => at))),
    Date.now() / 1000 - data.step_seconds) : 0;

  return <section className="stack compact performance" aria-labelledby={title}>
    <div className="row performance-header">
      <div>
        <h3 id={title}>Indicateurs de performance</h3>
        <p className="muted">Dernière minute, comparée à son objectif. Source : Prometheus, rafraîchi toutes les 10 s.</p>
      </div>
      <label htmlFor={selectId} className="row">Fenêtre
        <select id={selectId} value={range} onChange={(event) => setRange(event.target.value as MetricWindow)}>
          {WINDOWS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>
      </label>
    </div>
    <ResourceFeedback resource={metrics} label="Chargement des indicateurs de performance" />
    {data && !data.available && <Empty>Prometheus ne répond pas : démarrer le profil Docker d’observabilité (<code>obs</code>).</Empty>}
    {data?.available && <>
      {GROUPS.map((group) => <section key={group.key} className="stack compact" aria-label={group.title}>
        <h4>{group.title}</h4>
        <ul className="plain-list performance-kpis">
          {data.kpis.filter((kpi) => kpi.group === group.key).map((kpi) => <KpiCard key={kpi.key} kpi={kpi} />)}
        </ul>
      </section>)}
      <div className="performance-charts">
        {data.charts.map((chart) => <Chart key={chart.key} chart={chart} end={end} minutes={minutes} step={data.step_seconds} />)}
      </div>
      <h4 id={servicesTitle}>Trafic par service</h4>
      <p className="muted">Dernière minute, par service. Prometheus lit chaque service par son nom Docker : une instance à la fois quand il en a deux.</p>
      <ServiceTable items={data.services} title={servicesTitle} />
    </>}
  </section>;
}
