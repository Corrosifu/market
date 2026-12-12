import { formatDate } from "../api/format";
import type { ShipmentPromise } from "../api/orders";

function thresholds({ promised_from, promised_to }: ShipmentPromise) {
  return `Livraison estimée : le plus souvent avant le ${formatDate(promised_from)}, et au plus tard le ${formatDate(promised_to)} dans 9 cas sur 10.`;
}

export function DeliveryPromise({ promises, basisLabel }: { promises: ShipmentPromise[]; basisLabel: string }) {
  const current = promises.at(-1);
  const saturated = current?.reason === "HUB_SATURATED";
  const initial = saturated ? promises.find(({ version }) => version === 1) : undefined;

  return <section className="stack compact">
    <h4>Livraison estimée</h4>
    {current ? <>
      {saturated ? <p><strong>Forte affluence sur le site d’expédition : date de livraison non garantie.</strong></p> : <p>{thresholds(current)}</p>}
      {initial && <p className="muted"><s>
        <span>Estimation initiale</span>{" : "}{thresholds(initial)}
      </s></p>}
    </> : <p>Pas d’estimation de livraison pour cette commande.</p>}
    <p className="muted">Estimation établie sur {basisLabel}.</p>
  </section>;
}
