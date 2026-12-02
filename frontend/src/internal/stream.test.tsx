import { act, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { StreamNotice, useDashboardStream } from "./stream";

const now = "2026-01-02T08:00:00Z";
const feed = new TextEncoder();

function openStream() {
  let writer!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({ start(controller) { writer = controller; } });
  return {
    response: new Response(body, { headers: { "Content-Type": "text/event-stream; charset=utf-8" } }),
    report(age: number, threshold: number, alerts: unknown[] = []) {
      const event = { data_age_seconds: age, stale_after_seconds: threshold, alerts, hubs: [], delays: [], stream: {} };
      writer.enqueue(feed.encode(`data: ${JSON.stringify(event)}\n\n`));
    },
    close: () => writer.close(),
  };
}

function renderStream() {
  function View() {
    const stream = useDashboardStream("session-token");
    return <><StreamNotice stream={stream} />{stream.sample?.event.alerts.map((alert) =>
      <p key={alert.since}>{alert.message}</p>)}</>;
  }
  return render(<View />);
}

afterEach(() => vi.useRealTimers());

it("affiche l’âge reçu, le fait avancer sans trames et retire le bandeau après une trame fraîche", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] });
  const stream = openStream();
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(stream.response));
  renderStream();
  await act(async () => stream.report(8, 8, [{ kind: "spike", severity: "info", message: "Pic reçu", since: now }]));
  expect(screen.getByText("Pic reçu")).toBeVisible();
  expect(screen.queryByText(/Flux arrêté/)).toBeNull();
  await act(() => vi.advanceTimersByTimeAsync(1));
  expect(screen.getByText("Flux arrêté depuis 8 s")).toBeVisible();
  await act(() => vi.advanceTimersByTimeAsync(999));
  expect(screen.getByText("Flux arrêté depuis 9 s")).toBeVisible();
  await act(async () => stream.report(41, 12));
  expect(screen.getByText("Flux arrêté depuis 41 s")).toBeVisible();
  await act(async () => stream.report(1, 12));
  expect(screen.queryByText(/Flux arrêté/)).toBeNull();
  expect(screen.queryByText("Pic reçu")).toBeNull();
});

it("rouvre après une fermeture normale et un 408, espace les échecs et annule la reprise au démontage", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] });
  const initial = openStream();
  const recovered = openStream();
  const fetch = vi.fn<(path: string, init: RequestInit) => Promise<Response>>()
    .mockResolvedValueOnce(initial.response)
    .mockResolvedValueOnce(new Response(null, { status: 408 }))
    .mockResolvedValueOnce(recovered.response)
    .mockRejectedValue(new TypeError("Réseau indisponible"));
  vi.stubGlobal("fetch", fetch);
  const view = renderStream();
  await act(async () => initial.report(0, 29));
  await act(async () => initial.close());
  expect(fetch).toHaveBeenCalledTimes(1);
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(fetch).toHaveBeenCalledTimes(2);
  await act(() => vi.advanceTimersByTimeAsync(1999));
  expect(fetch).toHaveBeenCalledTimes(2);
  await act(() => vi.advanceTimersByTimeAsync(1));
  expect(fetch).toHaveBeenCalledTimes(3);
  const [path, options] = fetch.mock.calls[2];
  expect(path).toBe("/v1/dashboard/stream");
  expect(new Headers(options.headers).get("Authorization")).toBe("Bearer session-token");
  await act(async () => recovered.report(33, 29));
  expect(screen.getByText("Flux arrêté depuis 33 s")).toBeVisible();
  view.unmount();
  expect(options.signal?.aborted).toBe(true);

  fetch.mockClear();
  const retrying = renderStream();
  await act(async () => {});
  await act(() => vi.advanceTimersByTimeAsync(122_999));
  // 1 + 2 + 4 + 8 + 16 + 30 + 30 + 30 secondes.
  expect(fetch).toHaveBeenCalledTimes(9);
  retrying.unmount();
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(fetch).toHaveBeenCalledTimes(9);
});

it("affiche le refus SSE du serveur sans relancer en boucle", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] });
  const fetch = vi.fn().mockResolvedValue(Response.json({
    code: "forbidden", message: "Rôle insuffisant", trace_id: null,
  }, { status: 403 }));
  vi.stubGlobal("fetch", fetch);
  renderStream();
  await act(async () => {});
  expect(screen.getByRole("alert")).toHaveTextContent("403 · Rôle insuffisant");
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(fetch).toHaveBeenCalledTimes(1);
});
