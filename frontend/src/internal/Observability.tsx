import { useId } from "react";
import { useAnnouncement } from "../app/announcements";
import { useResource } from "../app/resource";
import { Empty } from "../components/Feedback";
import { dashboard, type ServiceHealth } from "./api";
import { DASHBOARD_LINKS } from "./observability-links";
import { PerformancePanel } from "./Performance";
import { HubSaturation, SagaNotice, ServiceSummary, SparkTrend } from "./ObservabilityPanels";
import { ResourceFeedback } from "./ResourceFeedback";
import { useStaleAge, type SparkMeasurement, type StreamSample } from "./stream";

const health = {
  ok: { tone: "ok", text: "Opérationnel" },
  degraded: { tone: "warn", text: "Dégradé" },
  down: { tone: "critical", text: "Indisponible" },
};
const number = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });

function HealthTable({ items, title }: { items: ServiceHealth[]; title: string }) {
  if (items.length === 0) return <Empty>Aucun service à afficher.</Empty>;
  return <div className="panel internal-table-panel internal-table-wrap" role="region" aria-labelledby={title} tabIndex={0}>
    <table className="internal-table" aria-labelledby={title}>
      <thead><tr>
        <th scope="col">Service</th><th scope="col">État</th>
        <th scope="col" className="internal-number">Latence</th>
      </tr></thead>
      <tbody>{items.map((service) => {
        const { tone, text } = health[service.status];
        return <tr key={service.name}>
          <th scope="row">{service.name}</th>
          <td><span className={`badge ${tone}`}>{text}</span></td>
          <td className="internal-number">{service.latency_ms === null ? "Non mesurée" : `${number.format(service.latency_ms)} ms`}</td>
        </tr>;
      })}</tbody>
    </table>
  </div>;
}

function SparkStatus({ live, rest, staleAfterSeconds }: {
  live?: SparkMeasurement;
  rest?: SparkMeasurement;
  staleAfterSeconds?: number;
}) {
  const measurement = live ?? rest;
  const progress = measurement?.progress;
  const age = progress?.age_seconds;
  const staleAge = useStaleAge(measurement?.receivedAt, age, staleAfterSeconds);
  const stale = staleAge !== undefined;
  const label = age == null ? "Aucune mesure Spark."
    : stale ? "Mesure périmée" : live ? "Mesure à jour" : "Dernière mesure reçue";
  useAnnouncement(progress ? `Flux Spark · ${label}` : undefined);

  if (!progress) return null;
  return <>
    {age == null ? <Empty>{label}</Empty> : <div className={stale ? "feedback stale row" : "feedback row"}>
      <span className={`badge ${stale ? "warn" : live ? "ok" : "neutral"}`}>{label}</span>
      <p>Âge de la mesure · {number.format(staleAge ?? age)} s</p>
    </div>}
    <dl className="row">
      <div>
        <dt>Lag Kafka</dt>
        <dd>{progress.kafka_lag == null ? "Non mesuré" : number.format(progress.kafka_lag)}</dd>
      </div>
      <div>
        <dt>Débit d’entrée</dt>
        <dd>{progress.input_rows_per_second == null ? "Non mesuré"
          : `${number.format(progress.input_rows_per_second)} lignes/s`}</dd>
      </div>
    </dl>
  </>;
}

export function ObservabilityTab({ token, liveSample, staleAfterSeconds }: {
  token: string;
  liveSample?: StreamSample;
  staleAfterSeconds?: number;
}) {
  const title = useId();
  const sparkTitle = useId();
  const services = useResource("services", async (signal) => {
    const data = await dashboard.services({ token, signal });
    return { items: data.items, spark: { progress: data.stream, receivedAt: performance.now() } };
  }, "services");
  const data = "data" in services.state ? services.state.data : undefined;
  const linksTitle = useId();
  return <>
    <PerformancePanel token={token} />
    <section className="stack compact" aria-labelledby={linksTitle}>
      <h3 id={linksTitle}>Tableaux de bord et traces</h3>
      <p className="muted">S’ouvrent dans un nouvel onglet. Grafana et Jaeger demandent le profil Docker d’observabilité.</p>
      <ul className="plain-list internal-dashboard-links">
        {DASHBOARD_LINKS.map(({ label, description, href }) => <li key={href}>
          <a className="panel text-link" href={href} target="_blank" rel="noopener noreferrer">
            <strong>{label}<span className="visually-hidden"> (nouvel onglet)</span></strong>
            <span className="muted">{description}</span>
          </a>
        </li>)}
      </ul>
    </section>
    <section className="stack compact">
      <div className="row">
        <h3 id={title}>Santé des services</h3>
        {data && <button className="button" type="button" disabled={services.updating} onClick={services.refresh}>
          Actualiser la santé des services
        </button>}
      </div>
      <p className="muted">Source : <code>/v1/dashboard/services</code></p>
      <ResourceFeedback resource={services} label="Chargement de la santé des services" />
      {data && <ServiceSummary items={data.items} />}
      {data && <HealthTable items={data.items} title={title} />}
    </section>
    <section className="stack compact" aria-labelledby={sparkTitle}>
      <h3 id={sparkTitle}>Flux Spark</h3>
      <p className="muted">Source : <code>/v1/dashboard/services</code> puis flux <code>/v1/dashboard/stream</code></p>
      <SparkStatus live={liveSample?.spark} rest={data?.spark} staleAfterSeconds={staleAfterSeconds} />
    </section>
    <SparkTrend measurement={liveSample?.spark ?? data?.spark} />
    <HubSaturation hubs={liveSample?.event.hubs} />
    <SagaNotice />
  </>;
}
