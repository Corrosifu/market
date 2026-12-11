import { HttpError, request } from "./client";

export interface OrderLine {
  sku: string;
  quantity: number;
}

export interface Order {
  id: string;
  status: "PENDING" | "CONFIRMED" | "CANCELLED";
  lines: OrderLine[];
  total_gbp: string;
  created_at: string;
  /** Réservé : renseigné quand le service `delivery` expose la promesse (v1 → v2). */
  delivery_promise?: DeliveryPromiseData | null;
}

export interface DeliveryPromiseData {
  /** Fourchette globale [p50, p90], en jours. */
  p50_days: number;
  p90_days: number;
  version: number;
  reason: string;
  synthetic: boolean;
}

export interface Shipment {
  id: string;
  order_id: string;
  seller_id: string;
  hub_id: string | null;
  status: "CREATED" | "PICKING" | "PACKED" | "HANDED_TO_CARRIER" | "IN_TRANSIT"
    | "AT_HUB" | "OUT_FOR_DELIVERY" | "DELIVERED" | "FAILED_ATTEMPT" | "RETURNED";
}

export interface ShipmentDetail extends Shipment {
  history: { status: Shipment["status"]; occurred_at: string }[];
}

export function getShipment(id: string, token: string, signal: AbortSignal) {
  return request<ShipmentDetail>(`/v1/shipments/${encodeURIComponent(id)}`, { token, signal });
}

export function placeOrder(lines: OrderLine[], key: string, token: string) {
  return request<{ id: string; status: "CONFIRMED" | "CANCELLED" }>("/v1/orders", {
    token, method: "POST", headers: { "Idempotency-Key": key }, body: JSON.stringify({ lines }),
  }).catch((error: unknown) => {
    if (error instanceof HttpError && (error.status === 409 || error.status === 503)) {
      const payload = error.payload as { id?: unknown; status?: unknown } | null;
      if (typeof payload?.id === "string" && payload.status === "CANCELLED") {
        return { id: payload.id, status: payload.status };
      }
    }
    throw error;
  });
}

export function getOrders(token: string, limit: number, offset: number, signal: AbortSignal) {
  return request<{ items: Order[]; total: number }>(`/v1/orders?limit=${limit}&offset=${offset}`, { token, signal });
}

export function getOrder(id: string, token: string, signal: AbortSignal) {
  return request<Order>(`/v1/orders/${encodeURIComponent(id)}`, { token, signal });
}

export function getShipments(id: string, token: string, signal: AbortSignal) {
  return request<Shipment[]>(`/v1/orders/${encodeURIComponent(id)}/shipments`, { token, signal });
}
