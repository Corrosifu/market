import { useId } from "react";
import { formatDate } from "../api/format";
import { useResource } from "../app/resource";
import { Empty } from "../components/Feedback";
import { dashboard, type HubLive, type StreamEvent } from "./api";
import { Inventory } from "./Inventory";
import { ResourceFeedback } from "./ResourceFeedback";
import { useStaleAge, type StreamSample } from "./stream";

const percent = new Intl.NumberFormat("fr-FR", { style: "percent", maximumFractionDigits: 1 });
const fillLabel = (value: number) => percent.format(value / 100);
const shipmentStatus: Readonly<Record<string, string>> = {
  CREATED: "Créée",
  PICKING: "En préparation",
  PACKED: "Emballée",
  HANDED_TO_CARRIER: "Remise au transporteur",
  IN_TRANSIT: "En transit",
  AT_HUB: "Au hub",
  OUT_FOR_DELIVERY: "En cours de livraison",
  DELIVERED: "Livrée",
  FAILED_ATTEMPT: "Tentative échouée",
  RETURNED: "Retournée",
};

function HubOccupancy({ live, receivedAt, saturationThreshold, staleAfterSeconds }: {
  live: HubLive | null;
  receivedAt: number;
  saturationThreshold: number;
  staleAfterSeconds: number;
}) {
  const staleAge = useStaleAge(receivedAt, live?.age_seconds, staleAfterSeconds);
  if (!live) return <span className="muted">Pas de mesure temps réel</span>;
  return <div className="stack compact">
    <div className="row">
      <strong>{fillLabel(live.occupancy_percent)}</strong>
      <span>{live.occupied} / {live.capacity}</span>
      {live.occupancy_percent >= saturationThreshold && <span className="badge critical">Saturé</span>}
      {staleAge !== undefined && <span className="badge warn">Mesure ancienne</span>}
    </div>
    <span className="internal-bar" aria-hidden="true" data-saturated={live.occupancy_percent >= saturationThreshold}>
      <span style={{ inlineSize: `${Math.min(100, Math.max(0, live.occupancy_percent))}%` }} />
      <i className="internal-bar-threshold" style={{ insetInlineStart: `${Math.min(100, Math.max(0, saturationThreshold))}%` }} />
    </span>
    <span className="muted">Fin de fenêtre · <time dateTime={live.window_end}>{formatDate(live.window_end)}</time></span>
    <span className="muted">Âge · {staleAge ?? Math.floor(live.age_seconds)} s</span>
  </div>;
}

function HubList({ token, liveSample }: { token: string; liveSample?: StreamSample }) {
  const title = useId();
  const hubs = useResource("hubs", async (signal) => {
    const data = await dashboard.hubs({ token, signal });
    return { ...data, receivedAt: performance.now() };
  }, "hubs");
  const rest = "data" in hubs.state ? hubs.state.data : undefined;
  const streamedHubs = liveSample?.event.hubs;
  const streamedAt = liveSample?.hubsReceivedAt;
  const sample = rest && streamedHubs && streamedAt !== undefined && streamedAt >= rest.receivedAt
    ? { ...rest, items: streamedHubs, receivedAt: streamedAt } : rest;
  return <section className="stack compact">
    <div className="row"><h3 id={title}>Hubs</h3>
      {sample && <button className="button" type="button" disabled={hubs.updating} onClick={hubs.refresh}>Actualiser les hubs</button>}
    </div>
    <ResourceFeedback resource={hubs} label="Chargement des hubs" />
    {sample && <p className="muted">Seuil de saturation · {fillLabel(sample.saturation_threshold_percent)}</p>}
    {sample && (sample.items.length === 0 ? <Empty>Aucun hub.</Empty> :
      <div className="panel internal-table-panel internal-table-wrap" role="region" aria-labelledby={title} tabIndex={0}>
        <table className="internal-table" aria-labelledby={title}>
          <thead><tr>
            <th scope="col">Hub</th><th scope="col">Occupation temps réel</th><th scope="col">Places réservées</th>
          </tr></thead>
          <tbody>{sample.items.map((hub) => <tr key={hub.hub_id}>
            <th scope="row">{hub.hub_id}</th>
            <td><HubOccupancy live={hub.live} receivedAt={sample.receivedAt}
              saturationThreshold={sample.saturation_threshold_percent} staleAfterSeconds={sample.live_stale_after_seconds} /></td>
            <td>{hub.held} / {hub.capacity} {hub.status === "SATURATED" ? "Saturé (réservations)" : "Ouvert"}</td>
          </tr>)}</tbody>
        </table>
      </div>)}
  </section>;
}

function DelayList({ token, liveEvent }: { token: string; liveEvent?: StreamEvent }) {
  const title = useId();
  const delays = useResource("delays", (signal) => dashboard.delays({ token, signal }), "delays");
  const data = "data" in delays.state ? delays.state.data : undefined;
  const items = data && (liveEvent?.delays ?? data.items);
  return <section className="stack compact">
    <div className="row"><h3 id={title}>Retards</h3>
      {data && <button className="button" type="button" disabled={delays.updating} onClick={delays.refresh}>Actualiser les retards</button>}
    </div>
    <ResourceFeedback resource={delays} label="Chargement des retards" />
    {data && <p className="muted">Seuil de retard · {data.threshold_minutes} min</p>}
    {items && (items.length === 0 ? <Empty>Aucune expédition en retard.</Empty> :
      <div className="panel internal-table-panel internal-table-wrap" role="region" aria-labelledby={title} tabIndex={0}>
        <table className="internal-table" aria-labelledby={title}>
          <thead><tr>
            <th scope="col">Expédition</th><th scope="col">Hub</th><th scope="col">Statut</th>
            <th scope="col">Dernier événement</th><th scope="col" className="internal-number">Retard</th>
          </tr></thead>
          <tbody>{items.map((delay) => <tr key={delay.shipment_id}>
            <th scope="row"><code>{delay.shipment_id}</code></th>
            <td>{delay.hub_id ?? "—"}</td>
            <td>{shipmentStatus[delay.status] ?? delay.status}</td>
            <td><time dateTime={delay.last_event_at}>{formatDate(delay.last_event_at)}</time></td>
            <td className="internal-number">{delay.delay_minutes} min</td>
          </tr>)}</tbody>
        </table>
      </div>)}
  </section>;
}

export function LogisticsTab({ token, liveEvent, liveSample }: {
  token: string;
  liveEvent?: StreamEvent;
  liveSample?: StreamSample;
}) {
  return <>
    <HubList token={token} liveSample={liveSample} />
    <DelayList token={token} liveEvent={liveEvent} />
    <Inventory token={token} />
  </>;
}
