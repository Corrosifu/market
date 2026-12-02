import { useId } from "react";
import { useResource } from "../app/resource";
import { Empty, Loading } from "../components/Feedback";
import { dashboard } from "./api";
import { DashboardFailure } from "./DashboardFailure";

function Users({ token }: { token: string }) {
  const title = useId();
  const { state, refresh } = useResource("users", (signal) => dashboard.users({ token, signal }));

  return <section className="stack compact" aria-labelledby={title}>
    <h3 id={title}>Utilisateurs</h3>
    {state.kind === "loading" && <Loading label="Chargement des utilisateurs" />}
    {(state.kind === "error" || state.kind === "stale") &&
      <DashboardFailure error={state.error} retry={refresh} stale={state.kind === "stale"} />}
    {"data" in state && (state.data.items.length === 0 ? <Empty>Aucun utilisateur.</Empty> :
      <div className="panel internal-table-panel">
        <table className="internal-table" aria-labelledby={title}>
          <thead><tr><th scope="col">Adresse e-mail</th><th scope="col">Rôle</th></tr></thead>
          <tbody>{state.data.items.map((user) => <tr key={user.id}>
            <td>{user.email}</td><td><code>{user.role}</code></td>
          </tr>)}</tbody>
        </table>
      </div>)}
  </section>;
}

function Matrix({ token }: { token: string }) {
  const title = useId();
  const { state, refresh } = useResource("access", (signal) => dashboard.access({ token, signal }));
  const matrix = "data" in state ? state.data : undefined;

  return <section className="stack compact">
    <h3 id={title}>Matrice des droits</h3>
    {state.kind === "loading" && <Loading label="Chargement de la matrice des droits" />}
    {(state.kind === "error" || state.kind === "stale") &&
      <DashboardFailure error={state.error} retry={refresh} stale={state.kind === "stale"} />}
    {matrix && (matrix.roles.length === 0 || matrix.rows.length === 0 ? <Empty>Aucun droit à afficher.</Empty> :
      <div className="panel internal-table-panel internal-table-wrap" role="region" aria-labelledby={title} tabIndex={0}>
        <table className="internal-table internal-matrix" aria-labelledby={title}>
          <thead><tr><th scope="col">Action</th>
            {matrix.roles.map((role) => <th scope="col" key={role}><code>{role}</code></th>)}
          </tr></thead>
          <tbody>{matrix.rows.map(({ action, allowed }) => <tr key={action}>
            <th scope="row"><code>{action}</code></th>
            {matrix.roles.map((role) => <td key={role}>
              {allowed[role] === true ? "Oui" : allowed[role] === false ? "Non" : "Non renseigné"}
            </td>)}
          </tr>)}</tbody>
        </table>
      </div>)}
  </section>;
}

export function AccessTab({ token }: { token: string }) {
  return <><Users token={token} /><Matrix token={token} /></>;
}
