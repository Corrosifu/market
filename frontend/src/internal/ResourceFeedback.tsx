import type { useResource } from "../app/resource";
import { Loading } from "../components/Feedback";
import { DashboardFailure } from "./DashboardFailure";

export function ResourceFeedback({ resource, label }: {
  resource: ReturnType<typeof useResource<unknown>>;
  label: string;
}) {
  const { state, refresh, updating } = resource;
  return <>
    {state.kind === "loading" && <Loading label={label} />}
    {updating && <p className="muted" role="status">Actualisation…</p>}
    {(state.kind === "error" || state.kind === "stale") &&
      <DashboardFailure error={state.error} retry={refresh} stale={state.kind === "stale"} />}
  </>;
}
