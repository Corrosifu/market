import { formatDate } from "../api/format";
import type { ShipmentPromise } from "../api/orders";

function thresholds({ promised_from, promised_to }: ShipmentPromise) {
  return `La moitié des colis comparables arrive avant le ${formatDate(promised_from)} (p50), neuf sur dix avant le ${formatDate(promised_to)} (p90)`;
}

export function DeliveryPromise({ promises, basisLabel }: { promises: ShipmentPromise[]; basisLabel: string }) {
  const current = promises.at(-1);
  const saturated = current?.reason === "HUB_SATURATED";
  const initial = saturated ? promises.find(({ version }) => version === 1) : undefined;

  return <section className="stack compact">
    <h4>Promesse de livraison</h4>
    {current ? <>
      <div className="row"><span className="badge neutral">version {current.version}</span></div>
      {saturated ? <p><strong>hub en tension : date non garantie</strong></p> : <p>{thresholds(current)}</p>}
      {initial && <p className="muted"><s>
        <span>version {initial.version}</span>{" · "}{thresholds(initial)}
      </s></p>}
    </> : <p>pas de promesse (commande importée)</p>}
    <p className="muted">{basisLabel}</p>
    <p className="muted">Base de référence constituée de colis synthétiques.</p>
  </section>;
}
