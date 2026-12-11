import { getBestSellers } from "../api/best-sellers";
import { formatDate } from "../api/format";
import { useResource } from "../app/resource";
import { Empty, Loading } from "../components/Feedback";

const LIMIT = 10;
const DAYS = 30;

export function BestSellers() {
  const { state } = useResource("best-sellers", (signal) => getBestSellers({ limit: LIMIT, days: DAYS, signal }));
  return <section className="stack" aria-labelledby="best-sellers-title">
    <h1 id="best-sellers-title">Meilleures ventes</h1>
    {state.kind === "loading" && <Loading label="Chargement des meilleures ventes" />}
    {state.kind === "error" && <div className="feedback failure" role="alert">
      Meilleures ventes indisponibles pour le moment.
    </div>}
    {"data" in state && <>
      <p className="muted">
        Produits les plus commandés sur {state.data.window_days} jours, calculé le {formatDate(state.data.generated_at)}.
        {state.data.synthetic_data && <> <span className="badge">Données de démonstration</span></>}
      </p>
      {state.data.items.length === 0 ? <Empty>Aucune vente sur la période.</Empty>
        : <ol className="best-sellers">{state.data.items.map((item) => <li key={item.sku} className="best-seller">
          <span className="best-seller-rank" aria-label={`Rang ${item.rank}`}>{item.rank}</span>
          <span className="best-seller-title">{item.title ?? item.sku}</span>
          <span className="muted">{item.units_sold} unité{item.units_sold > 1 ? "s" : ""} vendue{item.units_sold > 1 ? "s" : ""}</span>
        </li>)}</ol>}
    </>}
  </section>;
}
