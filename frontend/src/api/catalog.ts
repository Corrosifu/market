import { request } from "./client";

export type Availability = "available" | "low" | "out_of_stock";

export interface ProductImage {
  url: string;
  width: number;
  height: number;
}

export interface ProductPrice {
  /** Prix effectif à payer (remisé si une remise est en cours). */
  amount: string;
  currency: string;
  /** Prix catalogue barré ; null sans remise en cours. */
  list_amount?: string | null;
  discount_percent?: number | null;
  promotion_ends_at?: string | null;
}

export interface Product {
  id: string;
  title: string;
  category: string;
  seller_id: string;
  description: string | null;
  attributes: Record<string, unknown>;
  sku: string | null;
  price: ProductPrice | null;
  status: "active" | "inactive";
  in_stock: boolean | null;
  availability: Availability | null;
  images?: ProductImage[];
}

export interface CategorySchema {
  category: string;
  attributes: Record<string, {
    type: string | string[];
    required: boolean;
    enum?: unknown[] | null;
    minimum?: number | null;
    maximum?: number | null;
    pattern?: string | null;
  }>;
}

type ReadOptions = { token?: string; signal?: AbortSignal };

export function getProducts(filters: { first: number; category: string; q: string }, options: ReadOptions) {
  const query = new URLSearchParams({ first: String(filters.first) });
  if (filters.category) query.set("category", filters.category);
  if (filters.q) query.set("q", filters.q);
  return request<{ items: Product[] }>(`/v1/catalog/products?${query}`, { ...options, access: "public" });
}

/** Produits en remise active, triés par remise décroissante côté serveur (first ≤ 50). */
export function getPromotedProducts(first: number, options: ReadOptions) {
  return request<{ items: Product[] }>(`/v1/catalog/products?promoted=true&first=${first}`, { ...options, access: "public" });
}

export function getProduct(id: string, options: ReadOptions) {
  return request<Product>(`/v1/catalog/products/${encodeURIComponent(id)}`, { ...options, access: "public" });
}

export function getCategories(options: ReadOptions) {
  return request<{ items: string[] }>("/v1/catalog/categories", { ...options, access: "public" });
}

export function getCategorySchema(name: string, options: ReadOptions) {
  return request<CategorySchema>(`/v1/catalog/categories/${encodeURIComponent(name)}/schema`, {
    ...options, access: "public",
  });
}
