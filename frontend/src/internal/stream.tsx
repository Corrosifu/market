import { useEffect, useState } from "react";
import { useAnnouncement } from "../app/announcements";
import { connectDashboardStream, type StreamEvent, type StreamProgress } from "./api";
import { DashboardFailure } from "./DashboardFailure";

export interface StreamSample {
  event: StreamEvent;
  receivedAt: number;
  hubsReceivedAt?: number;
  spark?: SparkMeasurement;
}

export interface SparkMeasurement {
  progress: StreamProgress;
  receivedAt: number;
}

type StreamState = (
  | { kind: "connecting" | "reconnecting"; sample?: StreamSample }
  | { kind: "live"; sample: StreamSample }
  | { kind: "error"; sample?: undefined; error: unknown }
) & { staleAfterSeconds?: number };

export function useDashboardStream(token: string | null) {
  const [state, setState] = useState<StreamState>({ kind: "connecting" });
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    void connectDashboardStream({
      token,
      signal: controller.signal,
      onEvent: (event) => {
        const receivedAt = performance.now();
        setState((previous) => ({
          kind: "live",
          staleAfterSeconds: event.stale_after_seconds,
          sample: {
            event: {
              ...event,
              hubs: event.hubs ?? previous.sample?.event.hubs,
              delays: event.delays ?? previous.sample?.event.delays,
            },
            receivedAt,
            hubsReceivedAt: event.hubs !== undefined ? receivedAt : previous.sample?.hubsReceivedAt,
            spark: event.stream !== undefined ? { progress: event.stream, receivedAt } : previous.sample?.spark,
          },
        }));
      },
      onReconnect: () => setState((previous) => ({
        kind: "reconnecting", sample: previous.sample, staleAfterSeconds: previous.staleAfterSeconds,
      })),
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setState((previous) => ({
        kind: "error", error, staleAfterSeconds: previous.staleAfterSeconds,
      }));
    });
    return () => controller.abort();
  }, [token, revision]);

  return {
    ...state,
    retry: () => {
      setState((previous) => ({ kind: "connecting", staleAfterSeconds: previous.staleAfterSeconds }));
      setRevision((value) => value + 1);
    },
  };
}

export function useStaleAge(
  receivedAt: number | undefined, initialAge: number | null | undefined, threshold: number | undefined,
) {
  const [clock, setClock] = useState<{ receivedAt: number; initialAge: number; age: number }>();
  const age = clock && clock.receivedAt === receivedAt && clock.initialAge === initialAge ? clock.age : initialAge;

  useEffect(() => {
    if (receivedAt === undefined || initialAge == null || threshold === undefined) return;
    const received = receivedAt;
    const initial = initialAge;
    const limit = threshold;
    let timer: number;
    function tick() {
      const elapsedMs = performance.now() - received;
      const currentAge = initial + elapsedMs / 1000;
      if (currentAge > limit) setClock({ receivedAt: received, initialAge: initial, age: currentAge });
      const next = currentAge <= limit ? limit : Math.floor(currentAge) + 1;
      const delay = Math.min(1000, Math.max(1, Math.ceil((next - initial) * 1000 - elapsedMs)));
      timer = window.setTimeout(tick, delay);
    }
    tick();
    return () => window.clearTimeout(timer);
  }, [receivedAt, initialAge, threshold]);

  return threshold !== undefined && age != null && age > threshold ? Math.floor(age) : undefined;
}

export function StreamNotice({ stream }: { stream: ReturnType<typeof useDashboardStream> }) {
  const { sample } = stream;
  const staleAge = useStaleAge(sample?.receivedAt, sample?.event.data_age_seconds, sample?.event.stale_after_seconds);
  const stale = staleAge !== undefined;
  useAnnouncement(stale ? "Flux arrêté. Les données en temps réel sont périmées." : undefined);

  if (stream.kind === "error") return <DashboardFailure error={stream.error} retry={stream.retry} />;
  if (stale) return <p className="feedback stale">Flux arrêté depuis {staleAge} s</p>;
  if (stream.kind === "reconnecting") return <p className="muted" role="status">Reconnexion du flux…</p>;
  if (stream.kind === "connecting") return <p className="muted" role="status">Connexion au flux…</p>;
  return null;
}
