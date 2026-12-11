import { useId, useState } from "react";
import { lookupCatalogProduct, productLookupQuery } from "../api/catalog-graphql";
import { useResource } from "../app/resource";
import { Loading } from "../components/Feedback";

export function ProductGraphqlLookup({ id, token }: { id: string; token: string }) {
  const heading = useId();
  const variables = { id };
  const { state } = useResource(id, (signal) => lookupCatalogProduct(variables, token, signal));
  const [copyMessage, setCopyMessage] = useState("");

  async function copy() {
    try {
      await navigator.clipboard.writeText(JSON.stringify({ query: productLookupQuery, variables }, null, 2));
      setCopyMessage("Requête et variables copiées.");
    } catch {
      setCopyMessage("Copie indisponible. Sélectionnez la requête et les variables pour les copier.");
    }
  }

  return <section className="panel stack compact internal-graphql" aria-labelledby={heading}>
    <h3 id={heading}>Retrouver en GraphQL</h3>
    <div className="row">
      <button className="button" type="button" onClick={() => void copy()}>Copier</button>
      <p className={copyMessage ? "muted" : "visually-hidden"} role="status">{copyMessage}</p>
    </div>
    <p>Requête</p>
    <pre><code>{productLookupQuery}</code></pre>
    <p>Variables</p>
    <pre><code>{JSON.stringify(variables, null, 2)}</code></pre>
    <p>Réponse</p>
    {state.kind === "loading" && <Loading label="Chargement de la réponse GraphQL" />}
    {state.kind === "error" && <p className="feedback failure" role="alert">La relecture GraphQL a échoué.</p>}
    {state.kind === "ready" && <>
      {state.data.product === null && <p role="status">Produit introuvable.</p>}
      <pre><code>{JSON.stringify({ data: state.data }, null, 2)}</code></pre>
    </>}
  </section>;
}
