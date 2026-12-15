import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { App } from "./App";
import { SessionProvider } from "./session";
import { formatAmount } from "../api/format";

const workspaceLoad = vi.hoisted(() => {
  let release!: () => void;
  const ready = new Promise<void>((resolve) => { release = resolve; });
  return { ready, release };
});

vi.mock(import("../internal/index"), async (importOriginal) => {
  await workspaceLoad.ready;
  return importOriginal();
});

function tokenFor(role: string) {
  return `header.${btoa(JSON.stringify({ role, sub: `test-${role}` }))}.signature`;
}

const token = tokenFor("customer");

function open(path: string) {
  vi.stubGlobal("scrollTo", vi.fn());
  window.history.replaceState(null, "", `#${path}`);
  render(<SessionProvider><App /></SessionProvider>);
}

it("charge les crédits à l’ouverture, les pagine et recherche par titre ou auteur", async () => {
  const credits = Array.from({ length: 51 }, (_, index) => ({
    key: `photo-${index}`, title: `Photo ${index}`, author: index === 50 ? "Camille" : "Dominique",
    license: "CC BY 4.0", license_url: "https://example.test/license", page_url: "https://example.test/photo",
  }));
  const fetcher = vi.fn(async (path: string) => Response.json(path === "/images/credits.json" ? credits : { items: [] }));
  vi.stubGlobal("fetch", fetcher);
  open("/");
  expect(fetcher.mock.calls.map(([path]) => path)).not.toContain("/images/credits.json");
  expect(screen.getByRole("link", { name: "Crédits des images" })).toHaveAttribute("href", "#/credits");
  window.location.hash = "/credits";
  expect(await screen.findByText("Photo 0")).toBeVisible();
  expect(screen.queryByText("Photo 50")).not.toBeInTheDocument();
  const next = screen.getByRole("button", { name: "Suivante" });
  const previous = screen.getByRole("button", { name: "Précédente" });
  next.focus();
  fireEvent.click(next);
  expect(screen.getByText("Photo 50")).toBeVisible();
  expect(screen.queryByText("Photo 0")).not.toBeInTheDocument();
  expect(next).toBeDisabled();
  await waitFor(() => expect(previous).toHaveFocus());
  fireEvent.click(previous);
  expect(previous).toBeDisabled();
  await waitFor(() => expect(next).toHaveFocus());
  fireEvent.click(next);
  const search = screen.getByRole("searchbox", { name: "Rechercher par titre ou auteur" });
  const announcements = within(document.querySelector('[aria-live="polite"]') as HTMLElement);
  fireEvent.change(search, { target: { value: "  cAMille " } });
  expect(screen.getByText("Page 1 sur 1")).toBeVisible();
  expect(await announcements.findByText("1 résultat")).toBeInTheDocument();
  expect(screen.getByText("Photo 50")).toBeVisible();
  fireEvent.change(search, { target: { value: "Photo 4" } });
  expect(screen.getByText("Photo 42")).toBeVisible();
  expect(screen.queryByText("Photo 50")).not.toBeInTheDocument();
  expect(await announcements.findByText("11 résultats")).toBeInTheDocument();
  fireEvent.change(search, { target: { value: "introuvable" } });
  expect(screen.getByText("Aucun crédit trouvé.")).toBeVisible();
  expect(await announcements.findByText("0 résultat")).toBeInTheDocument();
  expect(fetcher.mock.calls.filter(([path]) => path === "/images/credits.json")).toHaveLength(1);
});

it("affiche les liens Web des crédits et rejette les autres protocoles", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json([
    { key: "face", title: "Face", author: "Camille", license: "CC BY 4.0",
      license_url: "https://example.test/license", page_url: "javascript:void(0)" },
    { key: "dos", title: "Dos", author: "Camille", license: "CC0",
      license_url: "//example.test/license", page_url: "http://example.test/photo" },
  ])));
  open("/credits");
  const license = await screen.findByRole("link", { name: "CC BY 4.0 (nouvel onglet)" });
  expect(license).toHaveAttribute("href", "https://example.test/license");
  expect(license).toHaveAttribute("target", "_blank");
  expect(license).toHaveAttribute("rel", "noopener noreferrer");
  expect(screen.getByRole("link", { name: "Page source : Dos (nouvel onglet)" }))
    .toHaveAttribute("href", "http://example.test/photo");
  expect(screen.queryByRole("link", { name: /Page source : Face/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /CC0/ })).not.toBeInTheDocument();
  expect(screen.getByRole("table", { name: "Attributions des photos du catalogue" })).toBeVisible();
  expect(screen.getByText("Image redimensionnée et recompressée")).toBeVisible();
});

it("annonce l’indisponibilité des crédits après le chargement", async () => {
  let complete!: (response: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { complete = resolve; })));
  open("/credits");
  expect(screen.getByText("Chargement des crédits…")).toBeVisible();
  await act(async () => complete(new Response(null, { status: 404 })));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Crédits indisponibles : les photos ne sont pas chargées sur cette pile",
  );
});

function credentials() {
  fireEvent.change(screen.getByLabelText("Adresse e-mail"), { target: { value: "test@example.test" } });
  fireEvent.change(screen.getByLabelText("Mot de passe"), { target: { value: "incorrect" } });
  fireEvent.click(screen.getByRole("button", { name: "Se connecter" }));
}

function productResponse(attributes: Record<string, unknown> = {}) {
  return Response.json({
    id: "p1", title: "Produit de test", category: "test", sku: "stock",
    price: { amount: "3.14" }, attributes, in_stock: true, status: "active",
  });
}

async function connectFromCheckout() {
  await screen.findByRole("heading", { name: "Produit de test" });
  fireEvent.change(screen.getByLabelText("Quantité"), { target: { value: "2" } });
  fireEvent.click(screen.getByRole("button", { name: "Ajouter au panier" }));
  window.location.hash = "/panier";
  fireEvent.click(await screen.findByRole("button", { name: "Valider la commande" }));
  await screen.findByRole("heading", { name: "Connexion" });
  expect(screen.getByText("Connectez-vous pour valider votre commande.")).toBeVisible();
  credentials();
}

async function openCheckout() {
  open("/produits/p1");
  await connectFromCheckout();
  const validate = await screen.findByRole("button", { name: "Valider la commande" });
  expect(screen.getByRole("spinbutton", { name: /Quantité/ })).toHaveValue(2);
  const summary = screen.getByRole("region", { name: "Récapitulatif" });
  expect(within(summary).getByText(formatAmount("6.28"), { normalizer: (text) => text })).toBeVisible();
  expect(screen.getByRole("link", { name: "Panier 2" })).toBeVisible();
  fireEvent.click(validate);
}

it("lie le refus de connexion au champ du mot de passe", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 401 })));
  open("/connexion");
  credentials();

  expect(await screen.findByText("Adresse e-mail ou mot de passe incorrect.")).toBeVisible();
  expect(screen.getByLabelText("Mot de passe")).toHaveAccessibleDescription("Adresse e-mail ou mot de passe incorrect.");
  // Le focus est déplacé par un effet après le rendu du message : on l'attend au lieu de le supposer immédiat.
  await waitFor(() => expect(screen.getByLabelText("Mot de passe")).toHaveFocus());
});

it("oriente le client et le vendeur selon leurs droits après connexion", async () => {
  const login = vi.fn()
    .mockReturnValueOnce(Response.json({ access_token: token }))
    .mockReturnValueOnce(Response.json({ access_token: tokenFor("seller") }));
  vi.stubGlobal("fetch", vi.fn((path: string) => {
    if (path === "/v1/auth/login") return login();
    if (path === "/v1/catalog/products/p1") return productResponse();
    if (path === "/v1/dashboard/overview") return new Response(null, { status: 503 });
    return Response.json({ items: [] });
  }));
  open("/interne");
  credentials();
  expect(await screen.findByRole("heading", { name: "Le tour du monde, livré chez vous." })).toBeVisible();

  window.location.hash = "/interne";
  expect(await screen.findByRole("heading", { name: "Accès réservé" })).toBeVisible();
  expect(screen.queryByRole("link", { name: "Espace interne" })).toBeNull();
  expect(screen.getByRole("link", { name: "Mes commandes" })).toBeVisible();

  fireEvent.click(screen.getByRole("button", { name: "Déconnexion" }));
  window.location.hash = "/produits/p1";
  await connectFromCheckout();
  const notice = await screen.findByText("Ce compte ne peut pas passer de commande.");
  expect(notice.closest('[aria-live="polite"]')).toBeInTheDocument();
  await screen.findByText("Chargement de l’espace interne…");
  const theme = screen.getByRole("button", { name: /^Passer au thème/ });
  expect(theme).toBeVisible();
  workspaceLoad.release();

  expect(await screen.findByRole("heading", { name: "Espace interne" })).toBeVisible();
  expect(screen.getByRole("button", { name: /^Passer au thème/ })).toBe(theme);
  expect(window.location.hash).toBe("#/interne");
  expect(screen.getByRole("link", { name: "Panier 2" })).toBeVisible();
});

it("garde le panier et la clé après une réponse incertaine puis affiche le total du service", async () => {
  const submitted: Array<{ key: string | null; body: unknown }> = [];
  vi.stubGlobal("fetch", vi.fn((path: string, init: RequestInit) => {
    if (path === "/v1/catalog/products/p1") return productResponse();
    if (path === "/v1/auth/login") return Response.json({ access_token: token });
    if (path === "/v1/orders" && init.method === "POST") {
      submitted.push({ key: new Headers(init.headers).get("Idempotency-Key"), body: JSON.parse(String(init.body)) });
      return submitted.length === 1 ? new Response(null, { status: 503 }) : Response.json({ id: "c1", status: "CONFIRMED" });
    }
    if (path.endsWith("/shipments")) return Response.json([
      { id: "exp1", order_id: "c1", seller_id: "s1", status: "IN_TRANSIT", hub_id: null },
    ]);
    if (path === "/v1/orders/c1") return Response.json({
      id: "c1", lines: [{ sku: "stock", quantity: 2 }], total_gbp: "8.42",
      status: "CONFIRMED", created_at: "2026-01-01T10:00:00Z",
    });
    throw new Error(`Requête inattendue : ${path}`);
  }));
  await openCheckout();
  expect(await screen.findByRole("alert")).toHaveTextContent("momentanément indisponible");
  expect(screen.getByText("Produit de test")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Réessayer la commande" }));

  expect(await screen.findByText(formatAmount("8.42"), { normalizer: (text) => text })).toBeVisible();
  expect(await screen.findByText("Acheminement")).toHaveAttribute("aria-current", "step");
  expect(submitted).toHaveLength(2);
  expect(submitted[0].key).toBeTruthy();
  expect(submitted[0].body).toEqual({ lines: [{ sku: "stock", quantity: 2 }] });
  expect(submitted[1]).toEqual(submitted[0]);
  await waitFor(() => expect(screen.getByRole("link", { name: "Panier 0" })).toBeVisible());
});

it("débloque le panier et envoie les quantités modifiées avec une nouvelle clé", async () => {
  const submitted: Array<{ key: string | null; body: unknown }> = [];
  vi.stubGlobal("fetch", vi.fn((path: string, init: RequestInit) => {
    if (path === "/v1/catalog/products/p1") return productResponse();
    if (path === "/v1/auth/login") return Response.json({ access_token: tokenFor("admin") });
    if (path === "/v1/orders" && init.method === "POST") {
      submitted.push({ key: new Headers(init.headers).get("Idempotency-Key"), body: JSON.parse(String(init.body)) });
      return new Response(null, { status: 503 });
    }
    throw new Error(`Requête inattendue : ${path}`);
  }));
  await openCheckout();
  const edit = await screen.findByRole("button", { name: "Modifier le panier" });
  expect(screen.getByText(/a peut-être été enregistrée/)).toBeVisible();
  expect(within(screen.getByRole("main")).getByRole("link", { name: "Mes commandes" }))
    .toHaveAttribute("href", "#/commandes");
  const quantity = screen.getByRole("spinbutton", { name: /Quantité/ });
  expect(quantity).toBeDisabled();
  fireEvent.click(edit);
  expect(quantity).toBeEnabled();
  fireEvent.change(quantity, { target: { value: "3" } });
  fireEvent.click(screen.getByRole("button", { name: "Valider la commande" }));

  await screen.findByRole("button", { name: "Modifier le panier" });
  expect(submitted).toHaveLength(2);
  expect(submitted[0].key).toBeTruthy();
  expect(submitted[1].key).toBeTruthy();
  expect(submitted[1].key).not.toBe(submitted[0].key);
  expect(submitted[1].body).toEqual({ lines: [{ sku: "stock", quantity: 3 }] });
});

it("efface la session sur un 401 du suivi et reprend la même commande après reconnexion", async () => {
  const shipments = vi.fn()
    .mockReturnValueOnce(new Response(null, { status: 401 }))
    .mockImplementation(() => Response.json([]));
  vi.stubGlobal("fetch", vi.fn((path: string) => {
    if (path === "/v1/auth/login") return Response.json({ access_token: token });
    if (path === "/v1/orders/c1/shipments") return shipments();
    if (path === "/v1/orders/c1") return Response.json({
      id: "c1", lines: [], total_gbp: "8.42", status: "CONFIRMED", created_at: "2026-01-01T10:00:00Z",
    });
    throw new Error(`Requête inattendue : ${path}`);
  }));
  open("/commandes/c1");
  credentials();

  const reconnect = await screen.findByRole("button", { name: "Se reconnecter" });
  expect(screen.getByRole("alert")).toHaveTextContent("Votre session a expiré");
  expect(screen.queryByRole("button", { name: "Déconnexion" })).toBeNull();
  expect(screen.queryByRole("heading", { name: "Commande c1" })).toBeNull();
  expect(shipments).toHaveBeenCalledTimes(1);
  fireEvent.click(reconnect);
  await waitFor(() => expect(window.location.hash).toBe("#/connexion"));
  credentials();

  expect(await screen.findByRole("heading", { name: "Commande c1" })).toBeVisible();
  expect(window.location.hash).toBe("#/commandes/c1");
  expect(await screen.findByText("Aucune expédition pour cette commande.")).toBeVisible();
});

it("annonce les résultats, la péremption et l’ajout au panier dans la même région polie", async () => {
  const products = vi.fn()
    .mockResolvedValueOnce(Response.json({ items: [await productResponse().json()] }))
    .mockResolvedValueOnce(new Response(null, { status: 503 }));
  vi.stubGlobal("fetch", vi.fn((path: string) => {
    if (path === "/v1/catalog/products/p1") return productResponse();
    if (path.includes("/categories")) return Response.json({ items: ["test"] });
    return products();
  }));
  open("/");
  const region = document.querySelector('[aria-live="polite"]');
  expect(region).toBeInTheDocument();
  expect(region).toBeEmptyDOMElement();
  await waitFor(() => expect(region).toHaveTextContent("1 produit affiché"));

  fireEvent.click(screen.getByRole("button", { name: "Actualiser" }));
  await waitFor(() => expect(region).toHaveTextContent("Données périmées."));
  fireEvent.click(screen.getByRole("link", { name: "Produit de test" }));
  fireEvent.click(await screen.findByRole("button", { name: "Ajouter au panier" }));
  await waitFor(() => expect(region).toHaveTextContent("Produit ajouté au panier."));
  expect(document.querySelector('[aria-live="polite"]')).toBe(region);
});

it("affiche les caractéristiques dans l’ordre du produit quand le schéma est indisponible", async () => {
  vi.stubGlobal("fetch", vi.fn((path: string) => {
    if (path === "/v1/catalog/products/p1") return productResponse({ taille: "M", couleur: "Ocre" });
    if (path.endsWith("/schema")) return new Response(null, { status: 503 });
    throw new Error(`Requête inattendue : ${path}`);
  }));
  await act(async () => open("/produits/p1"));

  const attributes = screen.getByRole("region", { name: "Caractéristiques" });
  expect(within(attributes).getAllByRole("term").map((term) => term.textContent)).toEqual(["taille", "couleur"]);
  expect(within(attributes).getAllByRole("definition").map((definition) => definition.textContent)).toEqual(["M", "Ocre"]);
  expect(screen.queryByRole("alert")).toBeNull();
});

it("propose les onglets Meilleures ventes, Promotions et Contact dans la navigation", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ items: [] })));
  window.location.hash = "/promotions";
  render(<SessionProvider><App /></SessionProvider>);
  expect(await screen.findByRole("heading", { name: "Promotions" })).toBeVisible();
  for (const name of ["Meilleures ventes", "Promotions", "Contactez-nous"]) {
    expect(within(screen.getByRole("navigation", { name: "Navigation principale" })).getByRole("link", { name })).toBeVisible();
  }
  expect(await screen.findByText("Aucune promotion en cours.")).toBeVisible();
});

it("affiche les promotions renvoyées par le serveur, sans filtrage côté client", async () => {
  const fetcher = vi.fn(async (_path: string) => Response.json({ items: [{
    id: "a", title: "Lampe remisée", category: "test", seller_id: "s", description: null, attributes: {}, sku: "a",
    status: "active", in_stock: true, availability: "available",
    price: { amount: "8.00", currency: "GBP", list_amount: "10.00", discount_percent: 20, promotion_ends_at: "2026-12-31T23:00:00Z" },
  }] }));
  vi.stubGlobal("fetch", fetcher);
  window.location.hash = "/promotions";
  render(<SessionProvider><App /></SessionProvider>);
  expect(await screen.findByRole("link", { name: "Lampe remisée" })).toBeVisible();
  expect(fetcher.mock.calls[0][0]).toBe("/v1/catalog/products?promoted=true&first=24");
  expect(screen.getByText("−20 %")).toBeVisible();
  expect(screen.getByText(/jusqu’au/)).toBeVisible();
  expect(screen.getByText(/Prix avant remise/).closest("del")?.textContent).toBe(`Prix avant remise : ${formatAmount("10.00")}`);
});

it("signale l’indisponibilité des promotions si le serveur refuse la requête", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ detail: "refusé" }, { status: 422 })));
  window.location.hash = "/promotions";
  render(<SessionProvider><App /></SessionProvider>);
  expect(await screen.findByRole("alert")).toHaveTextContent("Promotions indisponibles");
});

it("affiche les meilleures ventes et signale les données de démonstration", async () => {
  const fetcher = vi.fn(async (_path: string) => Response.json({
    window_days: 30, generated_at: "2026-12-11T09:00:00Z", synthetic_data: true,
    items: [{ rank: 1, sku: "SKU-1", units_sold: 12, title: "Lampe" }, { rank: 2, sku: "SKU-2", units_sold: 1, title: null }],
  }));
  vi.stubGlobal("fetch", fetcher);
  window.location.hash = "/meilleures-ventes";
  render(<SessionProvider><App /></SessionProvider>);
  expect(await screen.findByRole("heading", { name: "Meilleures ventes" })).toBeVisible();
  expect(await screen.findByText("Lampe")).toBeVisible();
  expect(screen.getByText("SKU-2")).toBeVisible();
  expect(screen.getByText("Données de démonstration")).toBeVisible();
  expect(screen.getByText("12 unités vendues")).toBeVisible();
  expect(fetcher.mock.calls[0][0]).toBe("/v1/orders/best-sellers?limit=10&days=30");
});

it("affiche une page Contactez-nous statique, sans formulaire", async () => {
  window.location.hash = "/contact";
  render(<SessionProvider><App /></SessionProvider>);
  expect(await screen.findByRole("heading", { name: "Contactez-nous" })).toBeVisible();
  expect(screen.getByText(/pas de service client ni de formulaire/)).toBeVisible();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.getByRole("link", { name: "contact@phileas.com" })).toHaveAttribute("href", "mailto:contact@phileas.com");
});
