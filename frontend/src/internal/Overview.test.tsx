import { act, fireEvent, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { formatAmount } from "../api/format";
import type { Alert, StreamEvent } from "./api";
import { emptyOverview, openInternal, openTestStream } from "./test-session";

const hour = "2026-03-19T13:00:00Z";
const makeAlert = (kind: Alert["kind"], severity: Alert["severity"], message: string): Alert =>
  ({ kind, severity, message, since: hour });

it("affiche les quatre KPI de la réponse, leur explication, les volumes horaires et le stock en tension", async () => {
  const { fetch } = await openInternal("catalog_manager", (path) => {
    if (path !== "/v1/dashboard/overview") throw new Error(`Requête inattendue : ${path}`);
    return Response.json({
      ...emptyOverview, orders_today: 17, orders_total: 42, revenue_gbp: "894.60",
      average_basket_gbp: "21.30", out_of_stock_rate_percent: 6.7, sales_window_hours: 8,
      hourly: [{ hour, orders: 13 }],
      stock_tension: [
        { sku: "fr-1", title: "Sac de randonnée", available: 2, units_per_hour: 4,
          level: "critical", hours_to_stockout: 0.5 },
        { sku: "fr-2", title: "Pochette", available: 6, units_per_hour: 0,
          level: "tension", hours_to_stockout: null },
      ],
    });
  });
  const kpis = await screen.findByRole("region", { name: "Indicateurs clés" });
  expect(kpis).toHaveTextContent("Commandes du jour 17");
  expect(kpis).toHaveTextContent(`Chiffre d’affaires ${formatAmount("894.60").replace(/\s/g, " ")}`);
  expect(kpis).toHaveTextContent(`Panier moyen ${formatAmount("21.30").replace(/\s/g, " ")}`);
  expect(kpis).toHaveTextContent("Taux de rupture 6,7 %");
  const disclosure = within(kpis).getByText("Panier moyen").closest("summary")!;
  fireEvent.click(disclosure);
  expect(disclosure.parentElement).toHaveAttribute("open");
  expect(within(kpis).getByText(/Chiffre d’affaires divisé par/)).toBeVisible();
  const chart = within(screen.getByRole("region", { name: "Commandes par heure (heure UTC)" }));
  expect(chart.getByText("13:00")).toHaveAttribute("datetime", hour);
  expect(chart.getByText("13")).toBeVisible();
  const stock = within(screen.getByRole("region", { name: "Produits en tension" }));
  expect(stock.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual([
    "Produit", "Stock", "Vente / h", "Rupture estimée",
  ]);
  expect(stock.getByText("Sac de randonnée")).toBeVisible();
  expect(stock.getByText(/dans 0,5\s*h/)).toBeVisible();
  expect(stock.getByText("—")).toBeVisible();
  expect(stock.getByText("ventes des 8 dernières heures (hypothèse)")).toBeVisible();
  expect(stock.queryByRole("button", { name: "Tout afficher" })).toBeNull();
  expect(stock.queryByRole("link", { name: "Voir tout le stock" })).toBeNull();
  expect(fetch.mock.calls.map(([path]) => path)).toEqual(["/v1/auth/login", "/v1/dashboard/overview"]);
});

it("affiche dix produits en tension, permet de déplier la liste et ouvre Logistique depuis le lien", async () => {
  const stream = openTestStream();
  const products = Array.from({ length: 12 }, (_, index) => ({
    sku: `sku-${index + 1}`, title: `Produit ${index + 1}`, available: index + 1,
    units_per_hour: 1, hours_to_stockout: index + 1, level: "tension",
  }));
  await openInternal("analyst", (path) => {
    if (path === "/v1/dashboard/stream") return stream.response;
    if (path === "/v1/dashboard/overview") return Response.json({ ...emptyOverview, stock_tension: products });
    if (path === "/v1/dashboard/hubs") return Response.json({ items: [], saturation_threshold_percent: 85 });
    if (path === "/v1/dashboard/shipments/delays") return Response.json({ items: [], threshold_minutes: 120 });
    if (path === "/v1/dashboard/stock") return Response.json({ items: [], total: 0 });
    throw new Error(`Requête inattendue : ${path}`);
  });
  const stock = within(await screen.findByRole("region", { name: "Produits en tension" }));
  const productRows = () => stock.getAllByRole("rowheader").map((cell) => cell.querySelector("strong")?.textContent);
  expect(productRows()).toEqual(products.slice(0, 10).map(({ title }) => title));
  expect(stock.getByText("10 sur 12 produits en tension")).toBeVisible();
  const toggle = stock.getByRole("button", { name: "Tout afficher" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(productRows()).toEqual(products.map(({ title }) => title));
  expect(stock.queryByText("10 sur 12 produits en tension")).toBeNull();
  fireEvent.click(stock.getByRole("button", { name: "Réduire la liste" }));
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(productRows()).toHaveLength(10);

  fireEvent.click(stock.getByRole("link", { name: "Voir tout le stock" }));
  const logistics = screen.getByRole("tab", { name: "Logistique" });
  expect(logistics).toHaveAttribute("aria-selected", "true");
  expect(logistics).toHaveFocus();
  expect(await screen.findByText("Aucune référence en stock.")).toBeVisible();
});

it("affiche l’âge renvoyé par le résumé et le met à jour lors de son actualisation", async () => {
  let age = 34;
  await openInternal("catalog_manager", () => Response.json({ ...emptyOverview, data_age_seconds: age }));
  expect(await screen.findByText("Âge des données : 34 s")).toBeVisible();

  age = 0;
  fireEvent.click(screen.getByRole("button", { name: "Actualiser les indicateurs" }));
  expect(await screen.findByText("Âge des données : 0 s")).toBeVisible();
});

it("remplace les alertes du résumé par la dernière trame, y compris lorsque la liste devient vide", async () => {
  let publisher!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({ start(controller) { publisher = controller; } });
  const stream = new Response(body, { headers: { "Content-Type": "text/event-stream" } });
  const alert: Alert = { kind: "spike", severity: "info", message: "Pic du résumé", since: hour };
  await openInternal("analyst", (path) => path === "/v1/dashboard/stream" ? stream
    : Response.json({ ...emptyOverview, alerts: [alert] }));

  function send(alerts: Alert[]) {
    const event: StreamEvent = {
      alerts, data_age_seconds: 0, stale_after_seconds: 8, hubs: [], delays: [], stream: {},
    };
    publisher.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`));
  }

  expect(await screen.findByText("Pic du résumé")).toBeVisible();
  await act(async () => send([{ ...alert, message: "Pic reçu du flux" }]));
  expect(screen.getByText("Pic reçu du flux")).toBeVisible();
  expect(screen.queryByText("Pic du résumé")).toBeNull();
  await act(async () => send([]));
  expect(screen.getByText("Aucune alerte.")).toBeVisible();
  expect(screen.queryByText("Pic reçu du flux")).toBeNull();
});

it("montre huit alertes par priorité et permet de consulter les autres", async () => {
  const critical = Array.from({ length: 7 }, (_, index) =>
    makeAlert("stock", "critical", `Stock critique ${index + 1}`));
  await openInternal("catalog_manager", () => Response.json({
    ...emptyOverview,
    alerts: [
      makeAlert("delay", "warning", "Expédition en retard"),
      makeAlert("stock", "warning", "Stock en tension"),
      makeAlert("delay", "warning", "Autre expédition en retard"),
      ...critical,
      makeAlert("hub_saturation", "warning", "Hub saturé"),
    ],
  }));
  const alerts = within(await screen.findByRole("region", { name: "Alertes" }));
  const displayed = alerts.getAllByRole("listitem");
  expect(displayed).toHaveLength(8);
  expect(displayed[0]).toHaveTextContent("Hub saturé");
  critical.forEach(({ message }, index) => expect(displayed[index + 1]).toHaveTextContent(message));
  expect(alerts.getByText("+ 3 autres alertes (retards : 2, stock : 1)")).toBeVisible();

  const showAll = alerts.getByRole("button", { name: "Tout afficher" });
  expect(showAll).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(showAll);
  expect(showAll).toHaveAttribute("aria-expanded", "true");
  expect(alerts.getAllByRole("listitem")).toHaveLength(11);
  expect(alerts.getByText("Expédition en retard")).toBeVisible();
  const opened = await screen.findByText("Liste des alertes dépliée.");
  expect(opened.closest('[aria-live="polite"]')).toBeInTheDocument();

  fireEvent.click(alerts.getByRole("button", { name: "Réduire la liste" }));
  expect(alerts.getAllByRole("listitem")).toHaveLength(8);
  const closed = await screen.findByText("Liste des alertes repliée.");
  expect(closed.closest('[aria-live="polite"]')).toBeInTheDocument();
});

it("résume toutes les catégories masquées et replie la liste lorsque le flux revient à huit alertes", async () => {
  const stream = openTestStream();
  const hubs = Array.from({ length: 9 }, (_, index) =>
    makeAlert("hub_saturation", "warning", `Hub saturé ${index + 1}`));
  const items = [
    ...hubs,
    makeAlert("payment", "critical", "Anomalie de paiement"),
    makeAlert("spike", "info", "Pic de commandes"),
    makeAlert("delay", "warning", "Expédition en retard"),
    makeAlert("stock", "warning", "Stock en tension"),
  ];
  await openInternal("analyst", (path) => path === "/v1/dashboard/stream" ? stream.response
    : Response.json({ ...emptyOverview, alerts: items }));
  const alerts = within(await screen.findByRole("region", { name: "Alertes" }));
  expect(alerts.getByText("+ 5 autres alertes (saturation : 1, paiement : 1, pic : 1, retards : 1, stock : 1)"))
    .toBeVisible();
  fireEvent.click(alerts.getByRole("button", { name: "Tout afficher" }));
  expect(alerts.getAllByRole("listitem")).toHaveLength(13);

  await act(async () => stream.report({ alerts: hubs.slice(0, 8) }));
  expect(alerts.queryByRole("button", { name: "Réduire la liste" })).not.toBeInTheDocument();
  const closed = await screen.findByText(/Liste des alertes repliée\./);
  expect(closed.closest('[aria-live="polite"]')).toBeInTheDocument();

  await act(async () => stream.report({ alerts: items }));
  expect(alerts.getByRole("button", { name: "Tout afficher" })).toHaveAttribute("aria-expanded", "false");
  expect(alerts.getAllByRole("listitem")).toHaveLength(8);
});
