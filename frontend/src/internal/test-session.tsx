import { fireEvent, render, screen } from "@testing-library/react";
import { vi } from "vitest";
import { Announcements } from "../app/announcements";
import { SessionProvider, useSession } from "../app/session";
import type { Metrics, Overview, StreamEvent } from "./api";
import Internal from "./index";

export const emptyOverview: Overview = {
  orders_today: 0, orders_total: 0, revenue_gbp: "0.00", average_basket_gbp: "0.00", saturated_hubs: 0,
  delayed_shipments: 0, out_of_stock_rate_percent: 0, payment_failure_rate_percent: null,
  hourly: [], stock_tension: [], alerts: [], data_age_seconds: 0,
  sales_window_hours: 6,
};

export const unavailableMetrics: Metrics = {
  available: false, window: "30m", step_seconds: 30, kpis: [], charts: [], services: [],
};

function defaultResponse(path: string) {
  if (path === "/v1/dashboard/stream") {
    return new Response(new ReadableStream(), { headers: { "Content-Type": "text/event-stream" } });
  }
  if (path === "/v1/dashboard/overview") return Response.json(emptyOverview);
  if (path.startsWith("/v1/dashboard/metrics")) return Response.json(unavailableMetrics);
  throw new Error(`Requête inattendue : ${path}`);
}

export async function openInternal(
  role: string,
  respond: (path: string, init: RequestInit) => Response | Promise<Response> = defaultResponse,
) {
  const token = `header.${btoa(JSON.stringify({ role, sub: "internal-test" }))}.signature`;
  const fetch = vi.fn(async (path: string, init: RequestInit) =>
    path === "/v1/auth/login" ? Response.json({ access_token: token }) : respond(path, init));
  vi.stubGlobal("fetch", fetch);

  function SignIn() {
    const { session, signIn } = useSession();
    return session ? <Internal /> : <button onClick={() => {
      void signIn("internal@example.test", "test", new AbortController().signal);
    }}>Ouvrir la session</button>;
  }

  const view = render(<SessionProvider><Announcements><SignIn /></Announcements></SessionProvider>);
  fireEvent.click(screen.getByRole("button", { name: "Ouvrir la session" }));
  await screen.findByRole("heading", { name: "Espace interne" });
  return { fetch, token, unmount: view.unmount };
}

export function openTestStream() {
  let writer!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({ start(controller) { writer = controller; } });
  return {
    response: new Response(body, { headers: { "Content-Type": "text/event-stream" } }),
    report(event: Partial<StreamEvent>) {
      const data = { data_age_seconds: 0, stale_after_seconds: 15, alerts: [], ...event };
      writer.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(data)}\n\n`));
    },
    close: () => writer.close(),
  };
}
