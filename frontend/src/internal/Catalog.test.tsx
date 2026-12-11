import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Product } from "../api/catalog";
import { emptyOverview, openInternal } from "./test-session";

const product: Product = {
  id: "product-1", title: "Lampe de bureau", category: "lighting", sku: "SKU-1",
  seller_id: "seller-1", description: null, attributes: { material: "Métal" },
  price: { amount: "12.50", currency: "GBP" }, status: "active", in_stock: true, availability: "available",
};

const graphqlPath = "/v1/catalog/graphql";

function operation(init: RequestInit) {
  expect(init.method).toBe("POST");
  return JSON.parse(String(init.body)) as { query: string; variables: unknown };
}

async function openCatalog(role: string, respond?: (path: string, init: RequestInit) => Response | Promise<Response> | undefined) {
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
  Reflect.deleteProperty(navigator, "clipboard");
});

const lightingSchema = {
  category: "lighting",
  attributes: { material: { type: "string", enum: ["Métal", "Bois"], required: true } },
};

function changeField(dialog: HTMLElement, label: string | RegExp, value: string) {
  fireEvent.change(within(dialog).getByLabelText(label), { target: { value } });
}

it("crée un produit en GraphQL avec le prix exact et les attributs typés du nouveau schéma", async () => {
  const { fetch, token } = await openCatalog("seller", (path, init) => {
    if (path.endsWith("/lighting/schema")) return Response.json(lightingSchema);
    if (path.endsWith("/storage/schema")) return Response.json({
      category: "storage",
      attributes: { volume: { type: ["int", "long"], minimum: 1, maximum: 10, required: true } },
    });
    if (path === graphqlPath && operation(init).query.includes("createProduct")) {
      return Response.json({ data: { createProduct: { id: product.id } } });
    }
    if (path === graphqlPath) return Response.json({ data: { product } });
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
  const [, init] = fetch.mock.calls.find(([path]) => path === graphqlPath)!;
  const { query, variables } = operation(init);
  expect(query).toMatch(/mutation\s*\(\$input: ProductInput!\).*createProduct\(input: \$input\)/s);
  expect(query).not.toContain("Boîte pliable");
  expect(variables).toEqual({ input: {
    title: "Boîte pliable", category: "storage", priceGbp: "15.20", initialStock: 0, attributes: { volume: 4 },
  } });
  expect(new Headers(init.headers).get("Authorization")).toBe(`Bearer ${token}`);
});

it("rattache les erreurs GraphQL aux champs puis modifie le prix avec des variables", async () => {
  const write = vi.fn()
    .mockReturnValueOnce(Response.json({ data: null, errors: [{
      message: "Produit invalide.",
      extensions: { code: "BAD_USER_INPUT", fields: [
        { path: "price_gbp", message: "Prix refusé" },
        { path: "attributes.material", message: "Matériau refusé" },
      ] },
    }] }))
    .mockReturnValueOnce(Response.json({ data: { updateProduct: { id: product.id } } }));
  const { fetch } = await openCatalog("catalog_manager", (path, init) => {
    if (path.endsWith("/lighting/schema")) return Response.json({
      category: "lighting",
      attributes: { material: { type: "string", required: true, pattern: "(?i)^métal$" } },
    });
    if (path === graphqlPath && operation(init).query.includes("updateProduct")) return write();
    if (path === graphqlPath) return Response.json({ data: { product } });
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
  const writes = fetch.mock.calls.filter(([path, init]) => path === graphqlPath
    && operation(init).query.includes("updateProduct"));
  expect(writes).toHaveLength(2);
  const { query, variables } = operation(writes[1][1]);
  expect(query).toMatch(/mutation\s*\(\$id: ID!, \$input: ProductPatchInput!\).*updateProduct\(id: \$id, input: \$input\)/s);
  expect(query).not.toContain(product.id);
  expect(variables).toEqual({ id: product.id, input: { priceGbp: "25.40" } });
});

it.each([
  ["FORBIDDEN", "rôle insuffisant pour cette opération du catalogue", "403 · rôle insuffisant pour cette opération du catalogue"],
  ["UNAUTHENTICATED", "identité absente", "identité absente"],
  ["SERVICE_UNAVAILABLE", "inventaire indisponible", "inventaire indisponible"],
])("affiche le message associé à %s", async (code, message, expected) => {
  await openCatalog("catalog_manager", (path) => {
    if (path === graphqlPath) return Response.json({ data: null, errors: [{ message, extensions: { code } }] });
  });
  fireEvent.click(await screen.findByRole("button", { name: "Archiver Lampe de bureau" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(expected);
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
    if (path === graphqlPath) {
      expect(operation(init)).toEqual({ query: expect.stringContaining("deleteProduct(id: $id)"), variables: { id: product.id } });
      if (!deleted) return Response.json({ data: null, errors: [{ message: refusal, extensions: { code: "CONFLICT" } }] });
      return Response.json({ data: { deleteProduct: true } });
    }
  });
  const trigger = await screen.findByRole("button", { name: "Supprimer Lampe de bureau" });
  screen.getByRole("searchbox").focus();
  fireEvent.click(trigger);
  const dialog = screen.getByRole("dialog", { name: "Supprimer le produit" });
  const cancel = within(dialog).getByRole("button", { name: "Annuler" });
  const confirm = within(dialog).getByRole("button", { name: "Supprimer" });
  expect(cancel).toHaveFocus();
  expect(fetch.mock.calls.some(([path]) => path === graphqlPath)).toBe(false);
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
    if (path === graphqlPath) {
      const { query, variables } = operation(init);
      const mutation = status === "active" ? "archiveProduct" : "restoreProduct";
      expect(query).toContain(`${mutation}(id: $id)`);
      expect(variables).toEqual({ id: product.id });
      status = status === "active" ? "inactive" : "active";
      return Response.json({ data: { [mutation]: { id: product.id, status } } });
    }
  });
  fireEvent.click(await screen.findByRole("button", { name: "Archiver Lampe de bureau" }));
  const restore = await screen.findByRole("button", { name: "Réactiver Lampe de bureau" });
  fireEvent.change(screen.getByLabelText("Statut"), { target: { value: "inactive" } });
  expect(restore).toBeVisible();
  fireEvent.click(restore);
  expect(await screen.findByText("Aucun produit ne correspond aux filtres.")).toBeVisible();
  expect(fetch.mock.calls.filter(([path]) => path === graphqlPath)).toHaveLength(2);
});

it("relit le produit après chaque modification et copie la requête exécutée avec ses variables", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  let resolveFirst!: (result: Response) => void;
  const firstRead = new Promise<Response>((resolve) => { resolveFirst = resolve; });
  const read = vi.fn().mockReturnValueOnce(firstRead)
    .mockReturnValueOnce(Response.json({ data: { product: { id: product.id, title: "Deuxième relecture" } } }));
  const { fetch, token } = await openCatalog("catalog_manager", (path, init) => {
    if (path.endsWith("/lighting/schema")) return Response.json(lightingSchema);
    if (path === graphqlPath) {
      if (operation(init).query.includes("updateProduct")) return Response.json({ data: { updateProduct: { id: product.id } } });
      return read();
    }
  });
  async function edit(price: string) {
    fireEvent.click(await screen.findByRole("button", { name: "Modifier Lampe de bureau" }));
    const dialog = screen.getByRole("dialog", { name: "Modifier le produit" });
    await within(dialog).findByLabelText("material");
    changeField(dialog, /Prix/, price);
    fireEvent.click(within(dialog).getByRole("button", { name: "Enregistrer" }));
    return within(await screen.findByRole("region", { name: "Retrouver en GraphQL" }));
  }

  const first = await edit("25.40");
  expect(first.getByText("Chargement de la réponse GraphQL…")).toBeVisible();
  const [, init] = fetch.mock.calls.filter(([path]) => path === graphqlPath)[1];
  const payload = operation(init);
  expect(payload.query).toMatch(/query\s*\(\$id: ID!\).*product\(id: \$id\)/s);
  expect(payload.variables).toEqual({ id: product.id });
  expect(new Headers(init.headers).get("Authorization")).toBe(`Bearer ${token}`);
  expect(first.getByText(/query \(\$id: ID!\)/)).toBeVisible();
  expect(first.getByText(JSON.stringify(payload.variables, null, 2), { normalizer: (value) => value })).toBeVisible();
  fireEvent.click(first.getByRole("button", { name: "Copier" }));
  expect(await first.findByText("Requête et variables copiées.")).toBeVisible();
  expect(JSON.parse(writeText.mock.calls[0][0])).toEqual(payload);
  resolveFirst(Response.json({ data: { product: { id: product.id, title: "Première relecture" } } }));
  expect(await first.findByText(/Première relecture/)).toBeVisible();

  await edit("26");
  const second = within(await screen.findByRole("region", { name: "Retrouver en GraphQL" }));
  expect(await second.findByText(/Deuxième relecture/)).toBeVisible();
  expect(second.queryByText(/Première relecture/)).toBeNull();
  expect(read).toHaveBeenCalledTimes(2);
});

it("affiche l’échec de la relecture après création en gardant la requête copiable", async () => {
  await openCatalog("catalog_manager", (path, init) => {
    if (path.endsWith("/lighting/schema")) return Response.json(lightingSchema);
    if (path === graphqlPath && operation(init).query.includes("createProduct")) {
      return Response.json({ data: { createProduct: { id: "nouveau-produit" } } });
    }
    if (path === graphqlPath) {
      expect(operation(init).variables).toEqual({ id: "nouveau-produit" });
      return Response.json({ data: null, errors: [{ message: "Erreur interne." }] });
    }
  });
  fireEvent.click(await screen.findByRole("button", { name: "Nouveau produit" }));
  const dialog = screen.getByRole("dialog", { name: "Nouveau produit" });
  changeField(dialog, "Nom", "Lampe pour la démo");
  changeField(dialog, "Catégorie", "lighting");
  await within(dialog).findByLabelText("material");
  changeField(dialog, "material", "0");
  changeField(dialog, /Prix/, "15");
  changeField(dialog, "Stock initial", "5");
  fireEvent.click(within(dialog).getByRole("button", { name: "Créer le produit" }));
  const panel = within(await screen.findByRole("region", { name: "Retrouver en GraphQL" }));
  expect(await panel.findByRole("alert")).toHaveTextContent("La relecture GraphQL a échoué.");
  expect(panel.getByRole("button", { name: "Copier" })).toBeEnabled();
  expect(screen.getByText("Produit créé.")).toBeVisible();
});
