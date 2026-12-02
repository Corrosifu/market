import { act, fireEvent, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { emptyOverview, openInternal, openTestStream } from "./test-session";

const stock = { sku: "SKU/1", title: "Lampe de bureau", available: 2, reserved: 3 };
const hub = { hub_id: "hub-1", held: 20, capacity: 100, fill_percent: 20, status: "OPEN", live: null } as const;

async function openLogistics(role: string, write: () => Response) {
  const stream = openTestStream();
  const view = await openInternal(role, (path, init) => {
    if (path === "/v1/dashboard/stream") return stream.response;
    if (path === "/v1/dashboard/overview") return Response.json(emptyOverview);
    if (path === "/v1/dashboard/hubs") return Response.json({
      items: [hub], data_age_seconds: 0, saturation_threshold_percent: 81, live_stale_after_seconds: 960,
    });
    if (path === "/v1/dashboard/shipments/delays") return Response.json({ items: [], threshold_minutes: 97 });
    // Le cache du tableau peut encore renvoyer la quantité précédente après le PUT.
    if (path === "/v1/dashboard/stock") return Response.json({ items: [stock], total: 1 });
    if (path === "/v1/inventory/SKU%2F1" && init.method === "PUT") return write();
    throw new Error(`Requête inattendue : ${path}`);
  });
  fireEvent.click(screen.getByRole("tab", { name: "Logistique" }));
  return { ...view, stream };
}

async function editStock() {
  const row = await screen.findByRole("row", { name: /SKU\/1/ });
  fireEvent.click(within(row).getByRole("button", { name: "Modifier le stock de SKU/1" }));
  return within(row);
}

it("laisse logistics modifier le stock et recharge la liste après la réponse de l’inventaire", async () => {
  const { fetch, token } = await openLogistics("logistics", () => Response.json({ ...stock, available: 8 }));
  const row = await editStock();
  fireEvent.change(row.getByLabelText("Quantité disponible"), { target: { value: "-1" } });
  fireEvent.click(row.getByRole("button", { name: "Enregistrer" }));
  expect(row.getByLabelText("Quantité disponible")).toHaveAttribute("aria-invalid", "true");
  expect(fetch.mock.calls.some(([, init]) => init.method === "PUT")).toBe(false);
  fireEvent.change(row.getByLabelText("Quantité disponible"), { target: { value: "8" } });
  fireEvent.click(row.getByRole("button", { name: "Enregistrer" }));
  const write = fetch.mock.calls.find(([, init]) => init.method === "PUT");
  expect(write?.[0]).toBe("/v1/inventory/SKU%2F1");
  expect(JSON.parse(String(write?.[1].body))).toEqual({ available: 8 });
  expect(new Headers(write?.[1].headers).get("Authorization")).toBe(`Bearer ${token}`);
  expect(await row.findByRole("cell", { name: "8" })).toBeVisible();
  expect(fetch.mock.calls.filter(([path]) => path === "/v1/dashboard/stock")).toHaveLength(2);
});

it("affiche le 403 de l’inventaire sans afficher la quantité refusée", async () => {
  await openLogistics("ops", () => Response.json({ detail: "Rôle insuffisant" }, { status: 403 }));
  const row = await editStock();
  fireEvent.change(row.getByLabelText("Quantité disponible"), { target: { value: "8" } });
  fireEvent.click(row.getByRole("button", { name: "Enregistrer" }));
  expect(await row.findByRole("alert")).toHaveTextContent("403 · Rôle insuffisant");
  expect(row.getByRole("cell", { name: "2" })).toBeVisible();
});

it("actualise les hubs et les retards depuis les trames SSE sans perdre les seuils REST", async () => {
  const { stream } = await openLogistics("analyst", () => { throw new Error("Écriture inattendue"); });
  const row = within(await screen.findByRole("row", { name: /hub-1/ }));
  expect(row.getByRole("cell", { name: "20 / 100 Ouvert" })).toBeVisible();
  expect(await screen.findByText("Aucune expédition en retard.")).toBeVisible();
  expect(screen.queryByRole("button", { name: /Modifier le stock/ })).toBeNull();
  await act(async () => stream.report({
    hubs: [{ ...hub, status: "SATURATED", held: 89, fill_percent: 89 }],
    delays: [{ shipment_id: "exp-42", hub_id: hub.hub_id, status: "IN_TRANSIT",
      last_event_at: "2026-03-19T13:00:00Z", delay_minutes: 112 }],
  }));
  expect(row.getByRole("cell", { name: "89 / 100 Saturé (réservations)" })).toBeVisible();
  expect(screen.getByText(/81/)).toBeVisible();
  expect(screen.getByRole("row", { name: /exp-42/ })).toHaveTextContent("112");
  expect(screen.getByText(/97 min/)).toBeVisible();
  await act(async () => stream.report({ delays: [] }));
  expect(row.getByRole("cell", { name: "89 / 100 Saturé (réservations)" })).toBeVisible();
  expect(screen.getByText("Aucune expédition en retard.")).toBeVisible();
});

it("affiche l’occupation Spark reçue par SSE et signale une fenêtre ancienne", async () => {
  const { stream } = await openLogistics("analyst", () => { throw new Error("Écriture inattendue"); });
  const row = within(await screen.findByRole("row", { name: /hub-1/ }));
  expect(row.getByText("Pas de mesure temps réel")).toBeVisible();
  const windowEnd = "2026-03-19T13:00:00Z";
  const live = {
    occupied: 250, capacity: 300, occupancy_percent: 83.3, saturated: false,
    window_end: windowEnd, age_seconds: 42,
  };
  await act(async () => stream.report({ hubs: [{ ...hub, live }] }));
  const [occupancy, reservation] = row.getAllByRole("cell");
  expect(occupancy).toHaveTextContent("83,3");
  expect(occupancy).toHaveTextContent("250 / 300");
  expect(occupancy).toHaveTextContent("Âge · 42 s");
  expect(occupancy.querySelector("time")).toHaveAttribute("datetime", windowEnd);
  expect(within(occupancy).getByText("Saturé")).toBeVisible();
  expect(reservation).toHaveTextContent("20 / 100 Ouvert");
  expect(screen.getByRole("columnheader", { name: "Places réservées" })).toBeVisible();
  expect(row.queryByText("Mesure ancienne")).toBeNull();

  await act(async () => stream.report({ hubs: [{ ...hub, live: { ...live, age_seconds: 961 } }] }));
  expect(row.getByText("Mesure ancienne")).toBeVisible();
  expect(occupancy).toHaveTextContent("Âge · 961 s");
});
