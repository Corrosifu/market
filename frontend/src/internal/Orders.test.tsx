import { fireEvent, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { formatAmount, formatDate } from "../api/format";
import type { OrderItem } from "./api";
import { emptyOverview, openInternal } from "./test-session";

const first: OrderItem = {
  id: "12345678-order-1", customer_ref: "21ae01c24129", total_gbp: "38.57",
  status: "CONFIRMED", status_label: "Confirmée par le service", created_at: "2026-03-19T13:00:00Z",
  items_count: 5,
  lines: [
    { sku: "SK-1", title: "Cahier", quantity: 2, unit_price_gbp: "4.25" },
    { sku: "SK-2", title: "Crayon", quantity: 3, unit_price_gbp: "1.20" },
  ],
};
const second: OrderItem = { ...first, id: "order-2", customer_ref: "742a55c23179", total_gbp: "2.41" };

async function openOrders(page: (path: string) => Response) {
  const view = await openInternal("logistics", (path) => {
    if (path === "/v1/dashboard/stream") {
      return new Response(new ReadableStream(), { headers: { "Content-Type": "text/event-stream" } });
    }
    if (path === "/v1/dashboard/overview") return Response.json(emptyOverview);
    if (path.startsWith("/v1/dashboard/orders?")) return page(path);
    throw new Error(`Requête inattendue : ${path}`);
  });
  fireEvent.click(screen.getByRole("tab", { name: "Commandes" }));
  return view;
}

it("affiche les champs de la commande et pagine par limit et offset dans les deux sens", async () => {
  const { fetch, token } = await openOrders((path) => Response.json({
    items: path.endsWith("offset=0") ? Array.from({ length: 20 }, (_, index) => ({
      ...first, id: `order-${index}`, customer_ref: index === 0 ? first.customer_ref : String(index),
    })) : [second],
    total: 21,
  }));
  const table = await screen.findByRole("table", { name: "Commandes" });
  const row = within(table).getByRole("row", { name: /21ae01c24129/ });
  expect(row).toHaveTextContent(formatAmount("38.57").replace(/\s/g, " "));
  expect(row).toHaveTextContent("Confirmée par le service");
  expect(screen.getByRole("button", { name: "Page précédente" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Page suivante" }));
  expect(await within(table).findByText(second.customer_ref)).toBeVisible();
  expect(screen.getByRole("button", { name: "Page suivante" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Page précédente" }));
  expect(await within(table).findByText(first.customer_ref)).toBeVisible();
  const orders = fetch.mock.calls.filter(([path]) => path.startsWith("/v1/dashboard/orders?"));
  expect(orders.map(([path]) => path)).toEqual([
    "/v1/dashboard/orders?limit=20&offset=0",
    "/v1/dashboard/orders?limit=20&offset=20",
    "/v1/dashboard/orders?limit=20&offset=0",
  ]);
  expect(orders.every(([, init]) => new Headers(init.headers).get("Authorization") === `Bearer ${token}`)).toBe(true);
});

it("affiche le 403 de l’API sans conserver le tableau d’une page précédente", async () => {
  await openOrders((path) => path.endsWith("offset=0") ? Response.json({ items: [first], total: 21 })
    : Response.json({ code: "forbidden", message: "Rôle insuffisant", trace_id: null }, { status: 403 }));
  expect(await screen.findByText(first.customer_ref)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Page suivante" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("403 · Rôle insuffisant");
  expect(screen.queryByRole("table", { name: "Commandes" })).toBeNull();
  expect(screen.getByRole("tab", { name: "Commandes" })).toHaveAttribute("aria-selected", "true");
});

it("actualise les commandes de la page courante", async () => {
  let current = second;
  const { fetch } = await openOrders((path) => Response.json({
    items: path.endsWith("offset=0") ? [first] : [current], total: 21,
  }));
  expect(await screen.findByText(first.customer_ref)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Page suivante" }));
  expect(await screen.findByText(second.customer_ref)).toBeVisible();

  current = { ...second, status: "CANCELLED", status_label: "Annulée" };
  fireEvent.click(screen.getByRole("button", { name: "Actualiser" }));
  expect(await screen.findByText("Annulée")).toBeVisible();
  const pagination = screen.getByRole("navigation", { name: "Pagination des commandes" });
  expect(within(pagination).getByText("Page 2 sur 2")).toBeVisible();
  expect(fetch).toHaveBeenLastCalledWith("/v1/dashboard/orders?limit=20&offset=20", expect.anything());
});

it("résume les articles sur la ligne de la commande", async () => {
  await openOrders(() => Response.json({ items: [first], total: 1 }));
  const table = await screen.findByRole("table", { name: "Commandes" });
  const row = within(table).getByRole("row", { name: /21ae01c24129/ });
  expect(within(table).getAllByRole("row")).toHaveLength(2);
  expect(within(row).getByText("12345678")).toHaveAttribute("title", first.id);
  expect(within(row).getByRole("button", { name: /Copier/ })).toBeVisible();
  expect(within(row).getByText("5 articles · Cahier, Crayon")).toBeVisible();
  expect(within(row).getByText(formatDate(first.created_at))).toBeVisible();
});

it("déplie le détail et affiche les sous-totaux à partir des prix unitaires", async () => {
  await openOrders(() => Response.json({ items: [first], total: 1 }));
  const toggle = await screen.findByRole("button", { name: "Détail" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByRole("table", { name: /Articles de la commande/ })).toBeNull();
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  const details = screen.getByRole("table", { name: /Articles de la commande/ });
  expect(document.getElementById(toggle.getAttribute("aria-controls")!)).toContainElement(details);
  const row = within(details).getByRole("row", { name: /SK-1/ });
  expect(row).toHaveTextContent("Cahier");
  expect(row).toHaveTextContent(formatAmount("4.25").replace(/\s/g, " "));
  expect(row).toHaveTextContent(formatAmount("8.50").replace(/\s/g, " "));
  expect(within(details).getByRole("row", { name: /SK-2/ }))
    .toHaveTextContent(formatAmount("3.60").replace(/\s/g, " "));
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByRole("table", { name: /Articles de la commande/ })).toBeNull();
});

it("affiche un tiret pour le prix et le sous-total d’une ligne ancienne", async () => {
  await openOrders(() => Response.json({ items: [{
    ...first, items_count: 2, lines: [{ ...first.lines[0], unit_price_gbp: null }],
  }], total: 1 }));
  fireEvent.click(await screen.findByRole("button", { name: "Détail" }));
  const row = screen.getByRole("row", { name: /SK-1/ });
  expect(within(row).getAllByRole("cell").slice(-2).map((cell) => cell.textContent)).toEqual(["—", "—"]);
});
