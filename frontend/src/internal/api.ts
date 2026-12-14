import { EventStreamContentType, fetchEventSource } from "@microsoft/fetch-event-source";
import { HttpError, request } from "../api/client";

export interface DashboardError {
  code: string;
  message: string;
  trace_id: string | null;
}

export interface Alert {
  kind: "stock" | "hub_saturation" | "delay" | "payment" | "spike";
  severity: "critical" | "warning" | "info";
  message: string;
  since: string;
}

export interface HourlyOrders {
  hour: string;
  orders: number;
}

export interface StockTension {
  sku: string;
  title: string;
  available: number;
  units_per_hour: number;
  hours_to_stockout: number | null;
  level: "critical" | "tension";
}

export interface Overview {
  orders_today: number;
  orders_total: number;
  revenue_gbp: string;
  average_basket_gbp: string;
  saturated_hubs: number;
  delayed_shipments: number;
  out_of_stock_rate_percent: number;
  payment_failure_rate_percent: number | null;
  hourly: HourlyOrders[];
  stock_tension: StockTension[];
  sales_window_hours: number;
  alerts: Alert[];
  data_age_seconds: number;
}

export interface Page<T> {
  items: T[];
  total: number;
}

export interface OrderLine {
  sku: string;
  title: string;
  quantity: number;
  unit_price_gbp: string | null;
}

export interface OrderItem {
  id: string;
  status: "PENDING" | "CONFIRMED" | "CANCELLED";
  status_label: string;
  total_gbp: string;
  created_at: string;
  customer_ref: string;
  items_count: number;
  lines: OrderLine[];
}

export interface HubLive {
  occupied: number;
  capacity: number;
  occupancy_percent: number;
  saturated: boolean;
  window_end: string;
  age_seconds: number;
}

export interface Hub {
  hub_id: string;
  capacity: number;
  held: number;
  fill_percent: number;
  status: "OPEN" | "SATURATED";
  live: HubLive | null;
}

export interface Hubs {
  items: Hub[];
  saturation_threshold_percent: number;
  live_stale_after_seconds: number;
  data_age_seconds: number;
}

export interface ShipmentDelay {
  shipment_id: string;
  hub_id: string | null;
  status: string;
  last_event_at: string;
  delay_minutes: number;
}

export interface Delays {
  items: ShipmentDelay[];
  threshold_minutes: number;
}

export interface StockItem {
  sku: string;
  title: string;
  available: number;
  reserved: number;
}

export interface ServiceHealth {
  name: string;
  status: "ok" | "degraded" | "down";
  latency_ms: number | null;
}

export interface StreamProgress {
  kafka_lag?: number | null;
  input_rows_per_second?: number | null;
  age_seconds?: number | null;
}

export interface Services {
  items: ServiceHealth[];
  stream: StreamProgress;
}

export type MetricWindow = "15m" | "30m" | "1h" | "3h";
export type MetricUnit = "per_second" | "ms" | "seconds" | "percent" | "messages";

export interface MetricKpi {
  key: string;
  label: string;
  group: "throughput" | "latency" | "transfer";
  unit: MetricUnit;
  value: number | null;
  peak: number | null;
  objective: number | null;
  status: "ok" | "exceeded" | "tracked" | "no_data";
}

export interface MetricChart {
  key: string;
  title: string;
  unit: MetricUnit;
  objective: number | null;
  series: { key: string; label: string; points: [number, number][] }[];
}

export interface ServiceMetrics {
  service: string;
  instances_up: number | null;
  requests_per_second: number | null;
  p95_ms: number | null;
  error_percent: number | null;
}

export interface Metrics {
  available: boolean;
  window: MetricWindow;
  step_seconds: number;
  kpis: MetricKpi[];
  charts: MetricChart[];
  services: ServiceMetrics[];
}

export interface Access {
  roles: string[];
  rows: { action: string; allowed: Record<string, boolean> }[];
}

export interface User {
  id: string;
  email: string;
  role: string;
}

export interface StreamEvent {
  data_age_seconds: number;
  stale_after_seconds: number;
  hubs?: Hub[];
  delays?: ShipmentDelay[];
  stream?: StreamProgress;
  alerts: Alert[];
}

type ReadOptions = { token: string; signal: AbortSignal };

export const dashboard = {
  overview: (options: ReadOptions) => request<Overview>("/v1/dashboard/overview", options),
  orders: (options: ReadOptions, limit: number, offset: number) =>
    request<Page<OrderItem>>(`/v1/dashboard/orders?limit=${limit}&offset=${offset}`, options),
  hubs: (options: ReadOptions) => request<Hubs>("/v1/dashboard/hubs", options),
  delays: (options: ReadOptions) => request<Delays>("/v1/dashboard/shipments/delays", options),
  stock: (options: ReadOptions) => request<Page<StockItem>>("/v1/dashboard/stock", options),
  services: (options: ReadOptions) => request<Services>("/v1/dashboard/services", options),
  metrics: (options: ReadOptions, window: MetricWindow) =>
    request<Metrics>(`/v1/dashboard/metrics?window=${window}`, options),
  access: (options: ReadOptions) => request<Access>("/v1/dashboard/access", options),
  users: (options: ReadOptions) => request<{ items: User[] }>("/v1/auth/users", options),
};

interface StreamOptions extends ReadOptions {
  onEvent: (event: StreamEvent) => void;
  onReconnect: () => void;
}

const initialRetryMs = 1000;
const maximumRetryMs = 30_000;

export function connectDashboardStream({ token, signal, onEvent, onReconnect }: StreamOptions) {
  let retryMs = initialRetryMs;
  return fetchEventSource("/v1/dashboard/stream", {
    headers: { Authorization: `Bearer ${token}` },
    signal,
    openWhenHidden: true,
    async onopen(response) {
      if (!response.ok) {
        const payload: unknown = await response.json().catch(() => undefined);
        throw new HttpError(response.status, undefined, payload);
      }
      if (!response.headers.get("content-type")?.startsWith(EventStreamContentType)) {
        await response.body?.cancel();
        throw new Error("Type de flux inattendu");
      }
    },
    onmessage({ data }) {
      if (!data || signal.aborted) return;
      let event: StreamEvent | null;
      try {
        event = JSON.parse(data);
      } catch {
        return;
      }
      if (!event || !Number.isFinite(event.data_age_seconds) || !Number.isFinite(event.stale_after_seconds)
        || !Array.isArray(event.alerts)) return;
      retryMs = initialRetryMs;
      onEvent(event);
    },
    onclose() {
      // Une fermeture normale arrive à la fin de la durée maximale configurée côté serveur.
      throw new Error("Flux fermé");
    },
    onerror(error: unknown) {
      if (error instanceof HttpError && error.status >= 400 && error.status < 500
        && error.status !== 408 && error.status !== 429) {
        throw error;
      }
      onReconnect();
      const delay = retryMs;
      retryMs = Math.min(retryMs * 2, maximumRetryMs);
      return delay;
    },
  });
}
