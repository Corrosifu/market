import { act, fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { getOrder, getShipment, getShipments, type Shipment, type ShipmentDetail, type ShipmentPromise } from "../api/orders";
import { OrderPage } from "./Orders";

vi.mock("../api/orders", () => ({
  getOrder: vi.fn(),
  getShipment: vi.fn(),
  getShipments: vi.fn(),
}));

const initial: ShipmentPromise = {
  version: 1,
  promised_from: "2026-12-10T12:00:00Z",
  promised_to: "2026-12-13T15:00:00Z",
  basis_n: 1262,
  reason: "INITIAL",
  source_event_id: null,
  made_at: "2026-12-07T11:00:00Z",
};
const revised: ShipmentPromise = {
  ...initial, version: 2, reason: "HUB_SATURATED", source_event_id: "alert-1",
};
const shipment: Shipment = {
  id: "colis-1", order_id: "commande-1", seller_id: "vendeur-1", hub_id: "hub-1", status: "IN_TRANSIT",
};

function detail(item: Shipment, promises: ShipmentPromise[] = [initial]): ShipmentDetail {
  return {
    ...item, promises,
    basis_label: "1 262 colis livrés synthétiques du jeu de démonstration",
    history: [{ status: "PACKED", occurred_at: initial.made_at }],
  };
}

function renderOrder(items: Shipment[]) {
  vi.mocked(getOrder).mockReset().mockResolvedValue({
    id: shipment.order_id, status: "CONFIRMED", lines: [], total_gbp: "30", created_at: initial.made_at,
  });
  vi.mocked(getShipments).mockReset().mockResolvedValue(items);
  render(<OrderPage id={shipment.order_id} token="token" onExpired={vi.fn()} back="#/commandes" />);
}

it("charge un détail par colis au rendu et réutilise le détail pour l’historique", async () => {
  const second = { ...shipment, id: "colis-2" };
  const fetchDetail = vi.mocked(getShipment).mockReset()
    .mockImplementation(async (id) => detail(id === shipment.id ? shipment : second));
  renderOrder([shipment, second]);

  expect(await screen.findAllByRole("heading", { name: "Livraison estimée" })).toHaveLength(2);
  const histories = screen.getAllByText("Historique du colis");
  expect(histories[0].closest("details")).not.toHaveAttribute("open");
  expect(histories[1].closest("details")).not.toHaveAttribute("open");
  expect(fetchDetail.mock.calls.map(([id]) => id)).toEqual([shipment.id, second.id]);

  fireEvent.click(histories[0]);
  expect(await screen.findByText("Emballée")).toBeVisible();
  expect(fetchDetail).toHaveBeenCalledTimes(2);
});

it("recharge le détail avec Actualiser et affiche la révision malgré un statut inchangé", async () => {
  const fetchDetail = vi.mocked(getShipment).mockReset()
    .mockResolvedValueOnce(detail(shipment))
    .mockResolvedValueOnce(detail(shipment, [initial, revised]));
  renderOrder([shipment]);

  expect(await screen.findByRole("heading", { name: "Livraison estimée" })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Actualiser" }));
  expect(await screen.findByText(/date de livraison non garantie/)).toBeVisible();
  expect(screen.getByText(/date de livraison non garantie/)).toBeVisible();
  expect(fetchDetail).toHaveBeenCalledTimes(2);
});

it("recharge le détail lors de l’actualisation automatique du suivi", async () => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  try {
    const fetchDetail = vi.mocked(getShipment).mockReset()
      .mockResolvedValueOnce(detail(shipment))
      .mockResolvedValueOnce(detail(shipment, [initial, revised]));
    renderOrder([shipment]);

    expect(await screen.findByRole("heading", { name: "Livraison estimée" })).toBeVisible();
    await act(async () => vi.advanceTimersByTimeAsync(5000));
    expect(screen.getByText(/date de livraison non garantie/)).toBeVisible();
    expect(fetchDetail).toHaveBeenCalledTimes(2);
  } finally {
    vi.useRealTimers();
  }
});
