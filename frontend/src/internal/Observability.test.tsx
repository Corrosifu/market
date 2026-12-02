import { act, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { emptyOverview, openInternal, openTestStream } from "./test-session";

afterEach(() => vi.useRealTimers());

async function openObservability(services: () => Response) {
  const stream = openTestStream();
  const view = await openInternal("analyst", (path) => {
    if (path === "/v1/dashboard/stream") return stream.response;
    if (path === "/v1/dashboard/overview") return Response.json(emptyOverview);
    if (path === "/v1/dashboard/services") return services();
    throw new Error(`Requête inattendue : ${path}`);
  });
  fireEvent.click(screen.getByRole("tab", { name: "Observabilité" }));
  return { ...view, stream };
}

it("affiche les états et latences du service et signale une liste périmée après un échec", async () => {
  let failure = false;
  await openObservability(() => failure ? new Response(null, { status: 503 }) : Response.json({
    items: [{ name: "auth", status: "ok", latency_ms: 21.8 },
      { name: "delivery", status: "degraded", latency_ms: 153 },
      { name: "catalog", status: "down", latency_ms: null }],
    stream: { age_seconds: null },
  }));
  const table = await screen.findByRole("table", { name: "Santé des services" });
  expect(within(table).getByRole("row", { name: /auth/ })).toHaveTextContent(/Opérationnel.*21,8 ms/);
  expect(within(table).getByRole("row", { name: /delivery/ })).toHaveTextContent(/Dégradé.*153 ms/);
  expect(within(table).getByRole("row", { name: /catalog/ })).toHaveTextContent(/Indisponible.*Non mesurée/);
  failure = true;
  fireEvent.click(screen.getByRole("button", { name: "Actualiser la santé des services" }));
  expect(await screen.findByText("Données périmées.", { selector: "strong" })).toBeVisible();
  expect(table).toBeVisible();
});

it("déduit l’état de Spark de l’âge et du seuil de la trame SSE", async () => {
  const { stream } = await openObservability(() => Response.json({ items: [], stream: { age_seconds: null } }));
  const spark = within(screen.getByRole("region", { name: "Flux Spark" }));
  expect(await spark.findByText("Aucune mesure Spark.")).toBeVisible();
  await act(async () => stream.report({ stream: { age_seconds: 18 }, stale_after_seconds: 10 }));
  expect(spark.getByText("Mesure périmée")).toBeVisible();
  expect(spark.getByText(/18 s/)).toBeVisible();
  await act(async () => stream.report({ stream: { age_seconds: 18 }, stale_after_seconds: 25 }));
  expect(spark.getByText("Mesure à jour")).toBeVisible();
  await act(async () => stream.report({ stream: { age_seconds: null } }));
  expect(spark.getByText("Aucune mesure Spark.")).toBeVisible();
});

it("affiche le lag et le débit Spark en REST puis les actualise avec la trame SSE", async () => {
  const { stream } = await openObservability(() => Response.json({
    items: [], stream: { age_seconds: null, kafka_lag: 0, input_rows_per_second: null },
  }));
  const spark = within(screen.getByRole("region", { name: "Flux Spark" }));
  expect(await spark.findByText("0")).toBeVisible();
  expect(spark.getByText("Lag Kafka")).toBeVisible();
  expect(spark.getByText("Débit d’entrée")).toBeVisible();
  expect(spark.getByText("Non mesuré")).toBeVisible();
  await act(async () => stream.report({ stream: { age_seconds: 1, kafka_lag: null, input_rows_per_second: 2.5 } }));
  expect(spark.getByText("2,5 lignes/s")).toBeVisible();
  expect(spark.getByText("Non mesuré")).toBeVisible();
  expect(spark.queryByText("0")).toBeNull();
});

it("vieillit la mesure REST au seuil de la dernière trame, même après la perte du flux", async () => {
  vi.useFakeTimers({ toFake: ["performance"] });
  const { stream, fetch } = await openObservability(() => Response.json({
    items: [], stream: { age_seconds: 12 },
  }));
  const spark = within(screen.getByRole("region", { name: "Flux Spark" }));
  expect(await spark.findByText("Dernière mesure reçue")).toBeVisible();
  expect(spark.getByText(/12 s/)).toBeVisible();
  expect(spark.queryByText("Mesure à jour")).toBeNull();

  vi.useRealTimers();
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] });
  await act(async () => stream.report({ stale_after_seconds: 13 }));
  expect(spark.queryByText("Mesure périmée")).toBeNull();
  fetch.mockResolvedValueOnce(Response.json({ message: "Accès au flux refusé" }, { status: 403 }));
  await act(async () => stream.close());
  await act(() => vi.advanceTimersByTimeAsync(2000));
  expect(screen.getByRole("alert")).toHaveTextContent("403 · Accès au flux refusé");
  expect(spark.getByText("Mesure périmée")).toBeVisible();
  expect(spark.getByText(/14 s/)).toBeVisible();
});
