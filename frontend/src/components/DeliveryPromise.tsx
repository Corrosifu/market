import type { DeliveryPromiseData } from "../api/orders";

const days = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });

/** Emplacement de la promesse de livraison. N'affiche rien tant que l'API n'en fournit pas :
    aucune valeur n'est calculée ni inventée dans l'interface. */
export function DeliveryPromise({ promise }: { promise?: DeliveryPromiseData | null }) {
  if (!promise) return null;
  return <section className="panel panel-featured stack compact" aria-labelledby="delivery-promise-title">
    <h2 id="delivery-promise-title">Promesse de livraison</h2>
    <p><strong>Entre {days.format(promise.p50_days)} et {days.format(promise.p90_days)} jours</strong>
      <span className="badge neutral">version {promise.version}</span></p>
    <p className="muted">{promise.reason}</p>
    {promise.synthetic && <p className="muted">Estimation fondée sur des colis synthétiques.</p>}
  </section>;
}
