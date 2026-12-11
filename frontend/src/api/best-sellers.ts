import { request } from "./client";

export interface BestSellerItem {
  rank: number;
  sku: string;
  units_sold: number;
  title: string | null;
}

export interface BestSellers {
  window_days: number;
  generated_at: string;
  /** Vrai quand les ventes viennent du jeu de données de démonstration. */
  synthetic_data: boolean;
  items: BestSellerItem[];
}

export function getBestSellers(options: { limit?: number; days?: number; signal?: AbortSignal } = {}) {
  const query = new URLSearchParams();
  if (options.limit) query.set("limit", String(options.limit));
  if (options.days) query.set("days", String(options.days));
  const suffix = query.size ? `?${query}` : "";
  return request<BestSellers>(`/v1/orders/best-sellers${suffix}`, { signal: options.signal, access: "public" });
}
