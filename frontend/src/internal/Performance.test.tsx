import { fireEvent, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { Metrics } from "./api";
import { formatMetric } from "./Performance";
import { emptyOverview, openInternal, openTestStream } from "./test-session";

const metrics: Metrics = {
  available: true, window: "30m", step_seconds: 30,
  kpis: [
    { key: "gateway_rps", label: "Requêtes par seconde à travers la passerelle", group: "throughput", unit: "per_second",
      value: 0.49, peak: 0.5, objective: null, status: "tracked" },
    { key: "order_p95", label: "Commande (saga complète), p95", group: "latency", unit: "ms",
      value: 1500, peak: 2100, objective: 1000, status: "exceeded" },
    { key: "reads_p95", label: "Lectures des services, p95", group: "latency", unit: "ms",
      value: 72, peak: 83, objective: 1000, status: "ok" },
    { key: "spark_age", label: "Âge du dernier lot Spark", group: "transfer", unit: "seconds",
      value: null, peak: null, objective: null, status: "no_data" },
  ],
  charts: [{ key: "latency", title: "Latence (p95)", unit: "ms", objective: 1000, series: [
    { key: "orders", label: "Commande", points: [[1_797_000_000, 900], [1_797_000_030, 1500]] },
    { key: "reads", label: "Lectures", points: [] },
  ] }],
  services: [
    { service: "order", instances_up: 1, requests_per_second: 4, p95_ms: 120, error_percent: 25 },
    { service: "payment", instances_up: 0, requests_per_second: null, p95_ms: null, error_percent: null },
  ],
};

async function openPerformance(respond: (path: string) => Response) {
  const stream = openTestStream();
  const view = await openInternal("analyst", (path) => {
    if (path === "/v1/dashboard/stream") return stream.response;
    if (path === "/v1/dashboard/overview") return Response.json(emptyOverview);
    if (path === "/v1/dashboard/services") return Response.json({ items: [], stream: { age_seconds: null } });
    if (path.startsWith("/v1/dashboard/metrics")) return respond(path);
    throw new Error(`Requête inattendue : ${path}`);
  });
  fireEvent.click(screen.getByRole("tab", { name: "Observabilité" }));
  return view;
}

it("compare chaque indicateur à son objectif et signale les dépassements", async () => {
  await openPerformance(() => Response.json(metrics));
  const latency = within(await screen.findByRole("region", { name: "Latence" }));
  const order = latency.getByText("Commande (saga complète), p95").closest("li")!;
  expect(order).toHaveTextContent(/1,5 s.*objectif ≤ 1 s · pic : 2,1 s.*Objectif dépassé/);
  expect(latency.getByText("Lectures des services, p95").closest("li")).toHaveTextContent(/72 ms.*Objectif tenu/);
  const throughput = within(screen.getByRole("region", { name: "Débit" }));
  expect(throughput.getByText(/passerelle/).closest("li")).toHaveTextContent(/0,49 \/s.*Suivi, sans seuil/);
  const transfer = within(screen.getByRole("region", { name: "Santé du transfert" }));
  expect(transfer.getByText("Âge du dernier lot Spark").closest("li")).toHaveTextContent(/–.*Pas de donnée/);
});

it("trace les courbes avec la ligne d’objectif et le trafic par service", async () => {
  await openPerformance(() => Response.json(metrics));
  const chart = await screen.findByRole("img", { name: /Latence \(p95\), dernière valeur\. Commande : 1,5 s, Lectures : pas de donnée/ });
  expect(chart.querySelector("line.performance-objective")).not.toBeNull();
  expect(chart.querySelectorAll("polyline")).toHaveLength(1);
  const table = screen.getByRole("table", { name: "Trafic par service" });
  expect(within(table).getByRole("row", { name: /order/ })).toHaveTextContent(/Joignable.*4 \/s.*120 ms.*25 %/);
  expect(within(table).getByRole("row", { name: /payment/ })).toHaveTextContent(/Injoignable.*–.*–.*–/);
});

it("change de fenêtre et explique l’absence de Prometheus", async () => {
  const { fetch } = await openPerformance((path) => Response.json(
    path.endsWith("window=1h") ? { ...metrics, available: false, window: "1h", kpis: [], charts: [], services: [] } : metrics));
  await screen.findByRole("region", { name: "Débit" });
  fireEvent.change(screen.getByLabelText("Fenêtre"), { target: { value: "1h" } });
  expect(await screen.findByText(/Prometheus ne répond pas/)).toBeVisible();
  expect(fetch.mock.calls.map(([path]) => path)).toContain("/v1/dashboard/metrics?window=1h");
});

it("formate chaque unité", () => {
  expect(formatMetric(null, "ms")).toBe("–");
  expect(formatMetric(205, "ms")).toBe("205 ms");
  expect(formatMetric(19.12, "per_second")).toBe("19,12 /s");
  expect(formatMetric(1200, "messages")).toMatch(/^1\s200 msg$/);
});
