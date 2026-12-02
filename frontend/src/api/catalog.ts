import { request } from "./client";

export type Availability = "available" | "low" | "out_of_stock";

export interface ProductImage {
  url: string;
  width: number;
  height: number;
}

export interface Product {
  id: string;
  title: string;
  category: string;
  seller_id: string;
  description: string | null;
  attributes: Record<string, unknown>;
  sku: string | null;
  price: { amount: string; currency: string } | null;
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
