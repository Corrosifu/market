import { useEffect, useEffectEvent, useMemo, useState } from "react";

import { HttpError } from "../api/client";

type State<T> = { kind: "loading" } | { kind: "error"; error: unknown }
  | { kind: "ready"; data: T } | { kind: "stale"; data: T; error: unknown };

export function useResource<T>(key: string, load: (signal: AbortSignal) => Promise<T>, retainWithin?: string) {
  const [revision, setRevision] = useState(0);
  const request = useMemo(() => ({ key, scope: retainWithin }), [key, revision, retainWithin]);
  const [entry, setEntry] = useState<{ request: typeof request; state: State<T> }>();
  const loadCurrent = useEffectEvent(load);
  const refresh = () => setRevision((value) => value + 1);

  useEffect(() => {
    const controller = new AbortController();
    loadCurrent(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setEntry({ request, state: { kind: "ready", data } });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setEntry((previous) => {
          const sameScope = request.scope !== undefined && previous?.request.scope === request.scope;
          const state = previous?.request.key === request.key || sameScope ? previous?.state : undefined;
          const accessDenied = error instanceof HttpError && (error.status === 401 || error.status === 403);
          return state && "data" in state && !accessDenied
            ? { request, state: { kind: "stale", data: state.data, error } }
            : { request, state: { kind: "error", error } };
        });
      },
    );
    return () => controller.abort();
  }, [request]);

  const updating = retainWithin !== undefined && entry?.request.scope === retainWithin
    && entry.request !== request && "data" in entry.state;
  const state: State<T> = updating ? entry.state
    : entry?.request.key === key ? entry.state : { kind: "loading" };
  return { state, refresh, updating };
}
