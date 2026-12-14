from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field

type OrderStatus = Literal["PENDING", "CONFIRMED", "CANCELLED"]
type ShipmentState = Literal["PREPARING", "IN_TRANSIT", "DELIVERED", "FAILED"]

Money = Annotated[str, Field(pattern=r"^\d+\.\d{2}$")]


class Items[T](BaseModel):
    items: list[T]


class Page[T](Items[T]):
    total: int


class HourlyOrders(BaseModel):
    hour: AwareDatetime
    orders: int


class StockItem(BaseModel):
    sku: str
    title: str
    available: int
    reserved: int


class StockTension(BaseModel):
    sku: str
    title: str
    available: int
    units_per_hour: float
    hours_to_stockout: float | None
    level: Literal["critical", "tension"]


class HubLive(BaseModel):
    occupied: int
    capacity: int
    occupancy_percent: float
    saturated: bool
    window_end: AwareDatetime
    age_seconds: float


class Hub(BaseModel):
    hub_id: str
    capacity: int
    held: int
    fill_percent: float
    status: Literal["OPEN", "SATURATED"]
    live: HubLive | None


class Hubs(Items[Hub]):
    saturation_threshold_percent: float
    live_stale_after_seconds: int
    data_age_seconds: float


class ShipmentDelay(BaseModel):
    shipment_id: str
    hub_id: str | None
    status: str
    last_event_at: AwareDatetime
    delay_minutes: int


class Delays(Items[ShipmentDelay]):
    threshold_minutes: int


class Alert(BaseModel):
    kind: Literal["stock", "hub_saturation", "delay", "payment", "spike"]
    severity: Literal["critical", "warning", "info"]
    message: str
    since: AwareDatetime


class Overview(BaseModel):
    orders_today: int
    orders_total: int
    revenue_gbp: Money
    average_basket_gbp: Money
    saturated_hubs: int
    delayed_shipments: int
    out_of_stock_rate_percent: float
    payment_failure_rate_percent: float | None
    hourly: list[HourlyOrders]
    stock_tension: list[StockTension] = Field(
        description="Liste complète des produits en tension, par rupture estimée croissante, "
        "puis par stock croissant. Les produits sans vente figurent en fin de liste.",
    )
    sales_window_hours: int = Field(ge=1)
    alerts: list[Alert]
    data_age_seconds: float


class OrderLine(BaseModel):
    sku: str
    quantity: int = Field(ge=1)
    unit_price_gbp: Money | None = None


class OrderItemLine(OrderLine):
    title: str


class OrderItem(BaseModel):
    id: str
    status: OrderStatus
    status_label: str
    total_gbp: Money
    created_at: AwareDatetime
    customer_ref: Annotated[str, Field(pattern="^[0-9a-f]{12}$")]
    items_count: int
    lines: list[OrderItemLine]


class ServiceHealth(BaseModel):
    name: str
    status: Literal["ok", "degraded", "down"]
    latency_ms: float | None


class StreamProgress(BaseModel):
    kafka_lag: int | None = None
    input_rows_per_second: float | None = None
    age_seconds: float | None = None


class Services(Items[ServiceHealth]):
    stream: StreamProgress


class AccessRow(BaseModel):
    action: str
    allowed: dict[str, bool]


class Access(BaseModel):
    roles: list[str]
    rows: list[AccessRow]


class DashboardError(BaseModel):
    code: str
    message: str
    trace_id: str | None


class StreamEvent(BaseModel):
    data_age_seconds: float
    stale_after_seconds: float
    hubs: list[Hub]
    delays: list[ShipmentDelay]
    stream: StreamProgress
    alerts: list[Alert]


type MetricWindow = Literal["15m", "30m", "1h", "3h"]
type MetricUnit = Literal["per_second", "ms", "seconds", "percent", "messages"]


class MetricKpi(BaseModel):
    key: str
    label: str
    group: Literal["throughput", "latency", "transfer"]
    unit: MetricUnit
    value: float | None = Field(description="Dernière minute")
    peak: float | None = Field(description="Maximum sur la fenêtre")
    objective: float | None = Field(description="Valeur maximale visée, absente pour un indicateur suivi sans seuil")
    status: Literal["ok", "exceeded", "tracked", "no_data"]


class MetricSeries(BaseModel):
    key: str
    label: str
    points: list[tuple[float, float]] = Field(description="Couples (horodatage Unix en secondes, valeur)")


class MetricChart(BaseModel):
    key: str
    title: str
    unit: MetricUnit
    objective: float | None
    series: list[MetricSeries]


class ServiceMetrics(BaseModel):
    service: str
    instances_up: int | None
    requests_per_second: float | None
    p95_ms: float | None
    error_percent: float | None


class Metrics(BaseModel):
    available: bool = Field(description="Faux si Prometheus n'a pas répondu (profil d'observabilité arrêté)")
    window: MetricWindow
    step_seconds: int
    kpis: list[MetricKpi]
    charts: list[MetricChart]
    services: list[ServiceMetrics]
