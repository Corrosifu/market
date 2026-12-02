import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { SessionProvider } from "../app/session";
import { Catalog } from "./Catalog";
import { ProductPage } from "./Product";

function renderCatalog(products: Promise<Response> | ((path: string) => Promise<Response>)) {
  vi.stubGlobal("fetch", vi.fn((path: string) => path.includes("/categories")
    ? Promise.resolve(Response.json({ items: [] }))
    : typeof products === "function" ? products(path) : products));
  render(<SessionProvider><Catalog /></SessionProvider>);
}

it("affiche la photo principale du catalogue ou une vignette sans URL WebP locale", async () => {
  const withoutPhoto = [
    { title: "Images vides", images: [] },
    { title: "Images absentes" },
    { title: "Photo distante", images: [{ url: "https://example.test/photo.webp", width: 320, height: 240 }] },
    { title: "Extension différente", images: [{ url: "/images/photo.png", width: 320, height: 240 }] },
  ].map((product, index) => ({ id: `fallback-${index}`, category: "test", price: null, ...product }));
  renderCatalog(Promise.resolve(Response.json({ items: [{
    id: "p1", title: "Sac", category: "test", price: null,
    images: [
      { url: "/images/sac.webp", width: 320, height: 240 },
      { url: "/images/dos.webp", width: 240, height: 320 },
    ],
  }, ...withoutPhoto] })));
  const photo = await screen.findByRole("img", { name: "Sac" });
  expect(photo).toHaveAttribute("src", "/images/sac.webp");
  expect(photo).toHaveAttribute("width", "320");
  expect(photo).toHaveAttribute("height", "240");
  expect(photo).toHaveAttribute("loading", "lazy");
  expect(photo).toHaveAttribute("decoding", "async");
  for (const { title } of withoutPhoto) {
    const link = screen.getByRole("link", { name: title });
    const card = link.closest("article");
    expect(card?.querySelector("svg.thumbnail")).toBeVisible();
    expect(card?.querySelector("img")).toBeNull();
  }
});

it("permet de choisir une photo de la fiche et rétablit la vignette sur erreur", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({
    id: "p1", title: "Sac", category: "test", attributes: {},
    images: [
      { url: "/images/sac.webp", width: 320, height: 240 },
      { url: "/images/dos.webp", width: 240, height: 320 },
    ],
  })));
  const { container } = render(<SessionProvider><ProductPage id="p1" add={vi.fn()} /></SessionProvider>);
  expect(await screen.findByRole("img", { name: "Sac" })).toHaveAttribute("src", "/images/sac.webp");
  expect(screen.getByRole("button", { name: "Afficher la photo 1", pressed: true })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Afficher la photo 2", pressed: false }));
  expect(screen.getByRole("button", { name: "Afficher la photo 2", pressed: true })).toBeVisible();
  expect(screen.getByRole("button", { name: "Afficher la photo 1", pressed: false })).toBeVisible();
  const photo = screen.getByRole("img", { name: "Sac" });
  expect(photo).toHaveAttribute("src", "/images/dos.webp");
  fireEvent.error(photo);
  expect(screen.queryByRole("img", { name: "Sac" })).not.toBeInTheDocument();
  expect(container.querySelector(".product-feature svg.thumbnail")).toBeVisible();
});

it("montre le squelette en attendant les produits", async () => {
  let complete!: (response: Response) => void;
  renderCatalog(new Promise((resolve) => { complete = resolve; }));
  expect(screen.getByText("Chargement des produits…")).toBeVisible();
  await act(async () => complete(Response.json({ items: [] })));
});

it("annonce l’échec puis un résultat vide après la relance", async () => {
  renderCatalog(vi.fn()
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(Response.json({ items: [] })));
  expect(await screen.findByRole("alert")).toHaveTextContent("momentanément indisponible");
  fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
  expect(await screen.findByText("Aucun produit trouvé.")).toBeVisible();
});

it("conserve la grille pendant la pagination, la recherche et le filtre, puis en cas d’échec", async () => {
  const items = Array.from({ length: 20 }, (_, index) => ({
    id: `p${index}`, title: `Produit ${index}`, category: "test", sku: null,
    price: null, attributes: {}, in_stock: null, availability: null, status: "active",
  }));
  let complete!: (response: Response) => void;
  const products = vi.fn((_path: string) => new Promise<Response>((resolve) => { complete = resolve; }))
    .mockResolvedValueOnce(Response.json({ items }));
  vi.stubGlobal("fetch", vi.fn((path: string) => path.includes("/categories")
    ? Promise.resolve(Response.json({ items: ["test"] }))
    : products(path)));
  render(<SessionProvider><Catalog /></SessionProvider>);
  expect(await screen.findByRole("link", { name: "Produit 0" })).toBeVisible();

  function expectUpdating() {
    expect(screen.getByText("Mise à jour des produits…")).toBeVisible();
    expect(screen.queryByText("Chargement des produits…")).toBeNull();
    expect(screen.getByRole("link", { name: "Produit 0" })).toBeVisible();
  }

  fireEvent.click(screen.getByRole("button", { name: "Afficher plus de produits" }));
  expectUpdating();
  expect(products).toHaveBeenLastCalledWith("/v1/catalog/products?first=40");
  await act(async () => complete(Response.json({ items })));
  expect(screen.queryByText("Mise à jour des produits…")).toBeNull();

  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "article" } });
  fireEvent.click(screen.getByRole("button", { name: "Rechercher" }));
  expectUpdating();
  expect(products).toHaveBeenLastCalledWith("/v1/catalog/products?first=20&q=article");

  fireEvent.change(screen.getByLabelText("Catégorie"), { target: { value: "test" } });
  expectUpdating();
  expect(products).toHaveBeenLastCalledWith("/v1/catalog/products?first=20&category=test&q=article");
  await act(async () => complete(new Response(null, { status: 503 })));
  expect(await screen.findByText("Données périmées.")).toBeVisible();
  expect(screen.getByRole("link", { name: "Produit 0" })).toBeVisible();
});

it("affiche les quatre états du stock et le prix en euros sur les cartes", async () => {
  const states = [
    ["available", "Disponible"], ["low", "Stock faible"], ["out_of_stock", "Épuisé"], [null, "Disponibilité inconnue"],
  ] as const;
  const items = states.map(([availability], index) => ({
    id: `p${index}`, title: `Produit ${index}`, category: "books", status: "active",
    sku: `SKU-${index}`, availability, available: 372,
    price: index === 0 ? { amount: "12.50", currency: "GBP" } : null,
  }));
  renderCatalog(Promise.resolve(Response.json({ items })));
  const cards = await screen.findAllByRole("article");

  states.forEach(([, label], index) => {
    expect(within(cards[index]).getByText(label)).toBeVisible();
    expect(cards[index]).not.toHaveTextContent("372");
  });
  expect(within(cards[0]).getByText("12,50 €")).toBeVisible();
  expect(within(cards[1]).getByText("Prix indisponible")).toBeVisible();
});

it("affiche le prix et explique pourquoi l’ajout au panier est désactivé pour un produit épuisé", async () => {
  const add = vi.fn();
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
    id: "p1", title: "Livre épuisé", category: "books", attributes: {},
    price: { amount: "12.50", currency: "GBP" }, sku: "SKU-1", status: "active",
    availability: "out_of_stock", in_stock: false,
  })));
  render(<SessionProvider><ProductPage id="p1" add={add} /></SessionProvider>);

  const button = await screen.findByRole("button", { name: "Ajouter au panier" });
  expect(screen.getByText("Épuisé")).toBeVisible();
  expect(screen.getByText("12,50 €")).toBeVisible();
  expect(button).toBeDisabled();
  expect(button).toHaveAccessibleDescription("Ce produit est épuisé.");
  fireEvent.click(button);
  expect(add).not.toHaveBeenCalled();
});
