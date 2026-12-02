import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Product } from "../api/catalog";
import { emptyOverview, openInternal } from "./test-session";

const product: Product = {
  id: "product-1", title: "Lampe de bureau", category: "lighting", sku: "SKU-1",
  seller_id: "seller-1", description: null, attributes: { material: "Métal" },
  price: { amount: "12.50", currency: "GBP" }, status: "active", in_stock: true, availability: "available",
};

async function openCatalog(role: string, respond?: (path: string, init: RequestInit) => Response | undefined) {
  const view = await openInternal(role, (path, init) => {
    const response = respond?.(path, init);
    if (response) return response;
    if (path === "/v1/dashboard/overview") return Response.json(emptyOverview);
    if (path === "/v1/dashboard/stream") {
      return new Response(new ReadableStream(), { headers: { "Content-Type": "text/event-stream" } });
    }
    if (path === "/v1/catalog/categories") return Response.json({ items: ["lighting", "storage"] });
    if (path.startsWith("/v1/catalog/products?")) return Response.json({ items: [product] });
    throw new Error(`Requête inattendue : ${path}`);
  });
  fireEvent.click(screen.getByRole("tab", { name: "Catalogue" }));
  return view;
}

it("laisse l’analyste filtrer le tableau sans demander les archivés ni exposer d’action d’écriture", async () => {
  const { fetch } = await openCatalog("analyst");
  const table = await screen.findByRole("table", { name: "Produits du catalogue" });
  expect(within(table).getByRole("row", { name: /Lampe de bureau/ })).toHaveTextContent("SKU-1");
  for (const name of ["Nouveau produit", "Modifier", "Archiver", "Réactiver", "Supprimer"]) {
    expect(screen.queryByRole("button", { name })).toBeNull();
  }
  fireEvent.change(screen.getByRole("searchbox", { name: "Rechercher un produit" }), { target: { value: "lampe" } });
  fireEvent.click(screen.getByRole("button", { name: "Rechercher" }));
  await screen.findByText(product.title);
  expect(fetch.mock.calls.filter(([path]) => path.startsWith("/v1/catalog/products?")).map(([path]) => path))
    .toEqual(["/v1/catalog/products?first=50", "/v1/catalog/products?first=50&q=lampe"]);
});

beforeEach(() => {
  // JSDOM ne fournit pas les méthodes de dialogue modal.
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: { configurable: true, value(this: HTMLDialogElement) { this.open = true; } },
    close: { configurable: true, value(this: HTMLDialogElement) { this.open = false; } },
  });
});

afterEach(() => {
  cleanup();
  Reflect.deleteProperty(HTMLDialogElement.prototype, "showModal");
  Reflect.deleteProperty(HTMLDialogElement.prototype, "close");
});

const lightingSchema = {
  category: "lighting",
  attributes: { material: { type: "string", enum: ["Métal", "Bois"], required: true } },
};

function changeField(dialog: HTMLElement, label: string | RegExp, value: string) {
  fireEvent.change(within(dialog).getByLabelText(label), { target: { value } });
}

it("crée un produit avec le prix exact et les attributs typés du nouveau schéma", async () => {
  const { fetch } = await openCatalog("seller", (path, init) => {
    if (path.endsWith("/lighting/schema")) return Response.json(lightingSchema);
    if (path.endsWith("/storage/schema")) return Response.json({
      category: "storage",
      attributes: { volume: { type: ["int", "long"], minimum: 1, maximum: 10, required: true } },
    });
    if (path === "/v1/catalog/products" && init.method === "POST") return Response.json(product, { status: 201 });
  });
  const button = await screen.findByRole("button", { name: "Nouveau produit" });
  expect(fetch.mock.calls.some(([path]) => path.includes("include_archived=true"))).toBe(true);
  fireEvent.click(button);
  const dialog = screen.getByRole("dialog", { name: "Nouveau produit" });
  changeField(dialog, "Nom", "Boîte pliable");
  changeField(dialog, "Catégorie", "lighting");
  await within(dialog).findByLabelText("material");
  changeField(dialog, "Catégorie", "storage");
  await within(dialog).findByLabelText("volume");
  expect(within(dialog).queryByLabelText("material")).toBeNull();
  changeField(dialog, /Prix/, "15,2");
  changeField(dialog, "Stock initial", "0");
  changeField(dialog, "volume", "11");
  const submit = within(dialog).getByRole("button", { name: "Créer le produit" });
  fireEvent.click(submit);
  expect(within(dialog).getByLabelText("volume")).toHaveAttribute("aria-invalid", "true");
  expect(fetch.mock.calls.some(([, init]) => init.method === "POST" && init.body?.toString().includes("Boîte pliable"))).toBe(false);
  changeField(dialog, "volume", "4");
  fireEvent.click(submit);
  expect(await screen.findByText("Produit créé.")).toBeVisible();
  expect(fetch).toHaveBeenCalledWith("/v1/catalog/products", expect.objectContaining({
    method: "POST",
    body: JSON.stringify({ title: "Boîte pliable", category: "storage", price_gbp: "15.20", initial_stock: 0, attributes: { volume: 4 } }),
  }));
});

it("laisse le serveur trancher un motif incompatible et rattache les deux erreurs 422 aux champs", async () => {
  const write = vi.fn()
    .mockReturnValueOnce(Response.json({ detail: [
      { loc: ["body", "price_gbp"], msg: "Prix refusé" },
      { loc: ["body", "attributes", "material"], msg: "Matériau refusé" },
    ] }, { status: 422 }))
    .mockReturnValueOnce(Response.json(product));
  const { fetch } = await openCatalog("catalog_manager", (path, init) => {
    if (path.endsWith("/lighting/schema")) return Response.json({
      category: "lighting",
      attributes: { material: { type: "string", required: true, pattern: "(?i)^métal$" } },
    });
    if (path === "/v1/catalog/products/product-1" && init.method === "PATCH") return write();
  });
  fireEvent.click(await screen.findByRole("button", { name: "Modifier Lampe de bureau" }));
  const dialog = screen.getByRole("dialog", { name: "Modifier le produit" });
  await within(dialog).findByLabelText("material");
  expect(within(dialog).queryByLabelText("Stock initial")).toBeNull();
  changeField(dialog, /Prix/, "21,35");
  const submit = within(dialog).getByRole("button", { name: "Enregistrer" });
  fireEvent.click(submit);
  await within(dialog).findByText("Prix refusé");
  const price = within(dialog).getByLabelText(/Prix/);
  expect(price).toHaveAttribute("aria-invalid", "true");
  expect(price).toHaveAccessibleDescription("Prix refusé");
  const material = within(dialog).getByLabelText("material");
  expect(material).toHaveAttribute("aria-invalid", "true");
  expect(material).toHaveAccessibleDescription("Matériau refusé");
  changeField(dialog, /Prix/, "25.40");
  fireEvent.click(submit);
  expect(await screen.findByText("Produit modifié.")).toBeVisible();
  expect(fetch).toHaveBeenCalledWith("/v1/catalog/products/product-1", expect.objectContaining({
    method: "PATCH", body: JSON.stringify({ price_gbp: "25.40" }),
  }));
});

it("refuse un nom court, un prix nul, un stock négatif et un attribut obligatoire vide sans requête", async () => {
  const { fetch } = await openCatalog("seller", (path) => {
    if (path.endsWith("/lighting/schema")) return Response.json(lightingSchema);
  });
  fireEvent.click(await screen.findByRole("button", { name: "Nouveau produit" }));
  const dialog = screen.getByRole("dialog", { name: "Nouveau produit" });
  changeField(dialog, "Nom", "AB");
  changeField(dialog, "Catégorie", "lighting");
  await within(dialog).findByLabelText("material");
  changeField(dialog, /Prix/, "0");
  changeField(dialog, "Stock initial", "-1");
  fetch.mockClear();
  const submit = within(dialog).getByRole("button", { name: "Créer le produit" });
  submit.focus();
  fireEvent.click(submit);
  expect(within(dialog).getByLabelText("Nom")).toHaveFocus();
  expect(fetch).not.toHaveBeenCalled();
  for (const [label, message] of [
    ["Nom", /au moins 3 caractères/],
    [/Prix/, /prix positif/],
    ["Stock initial", /entier/],
    ["material", /Renseignez cet attribut/],
  ] as const) {
    const field = within(dialog).getByLabelText(label);
    expect(field).toHaveAttribute("aria-invalid", "true");
    expect(field).toHaveAccessibleDescription(message);
  }
});

it("confirme la suppression au clavier et restaure le focus après refus ou actualisation", async () => {
  const refusal = "Ce produit a déjà été commandé, archivez-le plutôt.";
  let deleted = false;
  const { fetch } = await openCatalog("admin", (path, init) => {
    if (deleted && path.startsWith("/v1/catalog/products?")) return Response.json({ items: [] });
    if (path === "/v1/catalog/products/product-1" && init.method === "DELETE") {
      if (!deleted) return Response.json({ detail: refusal }, { status: 409 });
      return new Response(null, { status: 204 });
    }
  });
  const trigger = await screen.findByRole("button", { name: "Supprimer Lampe de bureau" });
  screen.getByRole("searchbox").focus();
  fireEvent.click(trigger);
  const dialog = screen.getByRole("dialog", { name: "Supprimer le produit" });
  const cancel = within(dialog).getByRole("button", { name: "Annuler" });
  const confirm = within(dialog).getByRole("button", { name: "Supprimer" });
  expect(cancel).toHaveFocus();
  expect(fetch.mock.calls.some(([, init]) => init.method === "DELETE")).toBe(false);
  fireEvent.keyDown(cancel, { key: "Tab", shiftKey: true });
  expect(confirm).toHaveFocus();
  fireEvent.keyDown(confirm, { key: "Tab" });
  expect(cancel).toHaveFocus();
  fireEvent.click(confirm);
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(refusal);
  fireEvent.click(cancel);
  expect(trigger).toHaveFocus();
  expect(screen.getByText(product.title)).toBeVisible();

  deleted = true;
  fireEvent.click(trigger);
  const confirmation = screen.getByRole("dialog", { name: "Supprimer le produit" });
  fireEvent.click(within(confirmation).getByRole("button", { name: "Supprimer" }));
  expect(await screen.findByText("Aucun produit ne correspond aux filtres.")).toBeVisible();
  expect(screen.getByRole("heading", { name: "Catalogue" })).toHaveFocus();
});

it("archive, filtre les inactifs et réactive le même produit", async () => {
  let status: Product["status"] = "active";
  const { fetch } = await openCatalog("catalog_manager", (path, init) => {
    if (path.startsWith("/v1/catalog/products?")) return Response.json({ items: [{ ...product, status }] });
    if (path.endsWith("/archive") || path.endsWith("/restore")) {
      expect(init.method).toBe("POST");
      status = path.endsWith("/archive") ? "inactive" : "active";
      return Response.json({ id: product.id, status });
    }
  });
  fireEvent.click(await screen.findByRole("button", { name: "Archiver Lampe de bureau" }));
  const restore = await screen.findByRole("button", { name: "Réactiver Lampe de bureau" });
  fireEvent.change(screen.getByLabelText("Statut"), { target: { value: "inactive" } });
  expect(restore).toBeVisible();
  fireEvent.click(restore);
  expect(await screen.findByText("Aucun produit ne correspond aux filtres.")).toBeVisible();
  expect(fetch).toHaveBeenCalledWith("/v1/catalog/products/product-1/restore", expect.objectContaining({ method: "POST" }));
});
