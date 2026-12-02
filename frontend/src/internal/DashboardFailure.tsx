import { HttpError } from "../api/client";
import { Failure } from "../components/Feedback";
import type { DashboardError } from "./api";

export function DashboardFailure({ error, retry, stale = false }: {
  error: unknown; retry: () => void; stale?: boolean;
}) {
  if (error instanceof HttpError && error.status === 403) {
    const body = error.payload as Partial<DashboardError> & { detail?: unknown } | null | undefined;
    const detail = typeof body?.message === "string" ? body.message
      : typeof body?.detail === "string" ? body.detail : "Accès refusé";
    return <div className="feedback failure"><p role="alert">403 · {detail}</p></div>;
  }
  return <Failure error={error} retry={retry} stale={stale} />;
}
