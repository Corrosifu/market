import type { ReactNode } from "react";
import type { Availability } from "../api/catalog";
import { errorMessage } from "../api/client";
import { useAnnouncement } from "../app/announcements";

export function Loading({ label }: { label: string }) {
  return <div className="feedback loading" role="status">
    <p>{label}…</p>
    <div className="skeleton" aria-hidden="true"><span /><span /><span /></div>
  </div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="feedback">{children}</div>;
}

export function Failure({ error, retry, stale = false }: { error: unknown; retry: () => void; stale?: boolean }) {
  useAnnouncement(stale ? "Données périmées." : undefined);
  return <div className={stale ? "feedback stale" : "feedback failure"}>
    <p role={stale ? undefined : "alert"}>
      {stale && <strong>Données périmées. </strong>}{errorMessage(error)}
    </p>
    <button className="button" type="button" onClick={retry}>Réessayer</button>
  </div>;
}

const stockLabels = {
  available: { tone: "ok", text: "Disponible" },
  low: { tone: "warn", text: "Stock faible" },
  out_of_stock: { tone: "critical", text: "Épuisé" },
  unknown: { tone: "neutral", text: "Disponibilité inconnue" },
};

export function Stock({ availability }: { availability: Availability | null }) {
  const { tone, text } = stockLabels[availability ?? "unknown"];
  return <span className={`badge ${tone}`}>{text}</span>;
}
