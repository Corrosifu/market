import asyncio
import hmac
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from market_common.roles import RIGHTS
from market_dashboard_api.adapters.http import HttpSource, RequestHttp
from market_dashboard_api.adapters.realtime import HubWindow, Realtime, seconds_since
from market_dashboard_api.application.metrics import PerformanceMetrics
from market_dashboard_api.application.polling import PollingRead, Sample
from market_dashboard_api.application.sources import (
    HubCapacity,
    Order,
    OrderShipment,
    Summary,
    read_delays,
    read_stock,
    read_titles,
)
from market_dashboard_api.config import Settings
from market_dashboard_api.models import (
    Access,
    AccessRow,
    Alert,
    Delays,
    Hub,
    HubLive,
    Hubs,
    Items,
    Metrics,
    MetricWindow,
    OrderItem,
    OrderItemLine,
    Overview,
    Page,
    Services,
    ShipmentState,
    StockItem,
    StockTension,
    StreamEvent,
    StreamProgress,
)

logger = logging.getLogger(__name__)


def _percentage(numerator: int, denominator: int) -> float:
    if not denominator:
        return 0.0
    return float((Decimal(numerator) * 100 / denominator).quantize(Decimal("0.1"), ROUND_HALF_UP))


def _status_label(order: Order, shipment_state: ShipmentState | None) -> str:
    if order.status == "PENDING":
        return "En attente"
    if order.status == "CANCELLED":
        return "Paiement en échec"
    match shipment_state:
        case "PREPARING":
            return "En préparation"
        case "IN_TRANSIT" | "FAILED":
            return "En transit"
        case "DELIVERED":
            return "Livrée"
        case None:
            return "Payée"


def access_matrix() -> Access:
    roles = sorted({str(role) if role is not None else "anonyme" for group in RIGHTS.values() for role in group})
    return Access(roles=roles, rows=[
        AccessRow(action=action, allowed={role: (None if role == "anonyme" else role) in group for role in roles})
        for action, group in RIGHTS.items()
    ])


class Dashboard:
    def __init__(self, settings: Settings, transport: RequestHttp, realtime: Realtime,
                 clock: Callable[[], float]) -> None:
        self.settings = settings
        self._clock = clock
        self._started_at = clock()
        self._active_alerts: dict[tuple[str, str], datetime] = {}
        self._order = HttpSource("order", settings.order_url, transport)
        self._delivery = HttpSource("delivery", settings.delivery_url, transport)
        inventory = HttpSource("inventory", settings.inventory_url, transport)
        self._catalog = HttpSource("catalog", settings.catalog_url, transport)
        auth = HttpSource("auth", settings.auth_url, transport)
        self.performance = PerformanceMetrics(settings, transport)
        self._services = [auth, self._catalog, self._order, inventory, self._delivery]
        self._services_lock = asyncio.Lock()
        self._services_sample: Sample[Services] | None = None
        period = settings.dashboard_poll_seconds
        self._summary = PollingRead("order summary", lambda: self._order.read("/v1/orders/summary", Summary),
                                    period, clock)
        self._hubs = PollingRead("hubs", lambda: self._delivery.read("/v1/hubs", Items[HubCapacity]), period, clock)
        self._delays = PollingRead("delays", lambda: read_delays(self._delivery, settings.shipment_delay_minutes),
                                   period, clock)
        self._stock = PollingRead("stock", lambda: read_stock(inventory, self._catalog),
                                  settings.dashboard_inventory_poll_seconds, clock)
        self._progress = PollingRead("realtime", realtime.latest, period, clock)
        self._hub_windows = PollingRead("hub occupancy", lambda: self._read_hub_windows(realtime), period, clock,
                                        retain_on_failure=False)
        self._readers = (self._summary, self._hubs, self._delays, self._stock, self._progress, self._hub_windows)

    async def _read_hub_windows(self, realtime: Realtime) -> dict[str, HubWindow]:
        await self._hubs.initialized()
        capacities = self._hubs.value_or(Items[HubCapacity](items=[])).items
        return await realtime.latest_hubs([hub.hub_id for hub in capacities])

    async def poll(self) -> None:
        async with asyncio.TaskGroup() as group:
            for reader in self._readers:
                group.create_task(reader.poll())

    async def wait_for_initial_reads(self) -> None:
        try:
            async with asyncio.timeout(5):
                await asyncio.gather(*(reader.initialized() for reader in self._readers))
        except TimeoutError:
            logger.warning("délai dépassé pour les premières lectures du dashboard")

    def data_age(self) -> float:
        timestamps = (
            reader.sample.read_at if reader.sample is not None else self._started_at
            for reader in (self._summary, self._hubs, self._delays)
        )
        return max(0.0, self._clock() - min(timestamps))

    def _hub_items(self, capacities: list[HubCapacity], now: datetime) -> list[Hub]:
        threshold = self._saturation_threshold_percent()
        windows = self._hub_windows.value_or({})
        hubs = []
        for capacity in capacities:
            fill = _percentage(capacity.held, capacity.capacity)
            window = windows.get(capacity.hub_id)
            live = None if window is None else HubLive(
                occupied=window.occupied, capacity=window.capacity,
                occupancy_percent=_percentage(window.occupied, window.capacity), saturated=window.saturated,
                window_end=window.window_end.astimezone(UTC), age_seconds=seconds_since(now, window.window_end),
            )
            hubs.append(Hub(hub_id=capacity.hub_id, capacity=capacity.capacity, held=capacity.held, fill_percent=fill,
                            status="SATURATED" if fill >= threshold else "OPEN", live=live))
        return hubs

    def _saturation_threshold_percent(self) -> float:
        return float(Decimal(str(self.settings.hub_saturation_threshold)) * 100)

    async def hubs(self) -> Hubs:
        await self._hubs.refresh(fresh=True)
        capacities = self._hubs.require("delivery").items
        await self._hub_windows.initialized()
        return Hubs(items=self._hub_items(capacities, datetime.now(UTC)),
                    saturation_threshold_percent=self._saturation_threshold_percent(),
                    live_stale_after_seconds=self.settings.hub_live_stale_after_seconds,
                    data_age_seconds=self.data_age())

    async def delays(self) -> Delays:
        await self._delays.refresh(fresh=True)
        return self._delays.require("delivery")

    async def stock(self) -> Page[StockItem]:
        await self._stock.refresh()
        return self._stock.require("inventory")

    async def orders(self, limit: int, offset: int) -> Page[OrderItem]:
        page = await self._order.read("/v1/orders", Page[Order], limit=limit, offset=offset)
        if not page.items:
            return Page[OrderItem](total=page.total, items=[])
        shipments, titles = await asyncio.gather(
            self._delivery.read(
                "/v1/shipments/by-orders", Items[OrderShipment], order_ids=",".join(order.id for order in page.items),
            ),
            read_titles(self._catalog, (line.sku for order in page.items for line in order.lines)),
        )
        states = {item.order_id: item.state for item in shipments.items}
        key = self.settings.pseudonymization_key.get_secret_value().encode()
        return Page[OrderItem](total=page.total, items=[
            OrderItem(id=order.id, status=order.status, status_label=_status_label(order, states.get(order.id)),
                      total_gbp=order.total_gbp, created_at=order.created_at,
                      customer_ref=hmac.digest(key, order.customer_id.encode(), "sha256").hex()[:12],
                      items_count=sum(line.quantity for line in order.lines),
                      lines=[
                          OrderItemLine(sku=line.sku, title=titles.get(line.sku, line.sku),
                                        quantity=line.quantity, unit_price_gbp=line.unit_price_gbp)
                          for line in order.lines
                      ])
            for order in page.items
        ])

    def progress(self, now: datetime) -> StreamProgress:
        sample = self._progress.value_or(None)
        if sample is None:
            return StreamProgress()
        return StreamProgress(kafka_lag=sample.kafka_lag, input_rows_per_second=sample.input_rows_per_second,
                              age_seconds=seconds_since(now, sample.recorded_at))

    async def metrics(self, window: MetricWindow) -> Metrics:
        return await self.performance.read(window, self._clock)

    async def services(self) -> Services:
        async with self._services_lock:
            sample = self._services_sample
            if sample is not None and self._clock() - sample.read_at < self.settings.dashboard_services_cache_seconds:
                return sample.value
            health = await asyncio.gather(*(source.health() for source in self._services))
            await self._progress.refresh()
            status = Services(items=health, stream=self.progress(datetime.now(UTC)))
            self._services_sample = Sample(status, self._clock())
            return status

    def _stock_tension(self, stock: list[StockItem], summary: Summary | None) -> list[StockTension]:
        units = summary.units_per_hour_by_sku if summary is not None else {}
        tension = []
        for item in stock:
            if item.available > self.settings.stock_tension_threshold:
                continue
            rate = units.get(item.sku, 0.0)
            tension.append(StockTension(
                sku=item.sku, title=item.title, available=item.available, units_per_hour=rate,
                hours_to_stockout=item.available / rate if rate > 0 else None,
                level="critical" if item.available <= self.settings.stock_critical_threshold else "tension",
            ))
        return tension

    def _alerts(self, stock: list[StockTension], hubs: list[Hub], delays: Delays,
                summary: Summary | None, now: datetime) -> list[Alert]:
        active: dict[tuple[str, str], datetime] = {}

        def first_seen(kind: str, entity: str = "") -> datetime:
            key = (kind, entity)
            active[key] = self._active_alerts.get(key, now)
            return active[key]

        alerts = [
            Alert(kind="stock", severity="critical" if item.level == "critical" else "warning",
                  message=f"{item.title} : {item.available} unité(s) en stock", since=first_seen("stock", item.sku))
            for item in stock
        ]
        threshold = self._saturation_threshold_percent()
        for hub in hubs:
            live = hub.live
            fill = live.occupancy_percent if live is not None else hub.fill_percent
            if fill >= threshold:
                message = f"Hub {hub.hub_id} saturé ({fill:.1f} %)"
                if live is not None and live.age_seconds > self.settings.hub_live_stale_after_seconds:
                    message += " · mesure ancienne"
                alerts.append(Alert(kind="hub_saturation", severity="warning", message=message,
                                    since=first_seen("hub_saturation", hub.hub_id)))
        alerts.extend(
            Alert(kind="delay", severity="warning",
                  message=f"Expédition {item.shipment_id} en retard ({item.delay_minutes} min)",
                  since=item.last_event_at + timedelta(minutes=delays.threshold_minutes))
            for item in delays.items
        )
        rate = summary.payment_failure_rate_percent if summary is not None else None
        if rate is not None and rate >= self.settings.payment_failure_alert_percent:
            alerts.append(Alert(kind="payment", severity="warning",
                                message=f"Anomalie de paiement ({rate:g} % d'échecs)", since=first_seen("payment")))
        if summary is not None and len(summary.hourly) > 1:
            *previous, current = summary.hourly
            previous_orders = sum(hour.orders for hour in previous)
            spike_threshold = previous_orders / len(previous) * self.settings.order_spike_factor
            if current.orders > 0 and current.orders >= spike_threshold:
                alerts.append(Alert(kind="spike", severity="info", message="Pic de commandes", since=current.hour))
        self._active_alerts = active
        return alerts

    async def overview(self) -> Overview:
        # Le résumé des commandes doit refléter une commande créée juste avant la requête.
        await asyncio.gather(self._summary.refresh(fresh=True), self._hubs.refresh(fresh=True),
                             self._delays.refresh(fresh=True), self._stock.refresh())
        summary = self._summary.require("order")
        capacities = self._hubs.require("delivery").items
        await self._hub_windows.initialized()
        now = datetime.now(UTC)
        hubs = self._hub_items(capacities, now)
        delays = self._delays.require("delivery")
        stock = self._stock.require("inventory").items
        tension = self._stock_tension(stock, summary)
        average = Decimal(summary.revenue_gbp) / summary.orders_total if summary.orders_total else Decimal(0)
        return Overview(
            orders_today=summary.orders_today, orders_total=summary.orders_total, revenue_gbp=summary.revenue_gbp,
            average_basket_gbp=format(average.quantize(Decimal("0.01"), ROUND_HALF_UP), ".2f"),
            saturated_hubs=sum(hub.status == "SATURATED" for hub in hubs), delayed_shipments=len(delays.items),
            out_of_stock_rate_percent=_percentage(sum(item.available == 0 for item in stock), len(stock)),
            payment_failure_rate_percent=summary.payment_failure_rate_percent, hourly=summary.hourly,
            stock_tension=sorted(tension, key=lambda item: (
                item.hours_to_stockout if item.hours_to_stockout is not None else float("inf"),
                item.available, item.sku,
            )),
            sales_window_hours=summary.sales_window_hours,
            alerts=self._alerts(tension, hubs, delays, summary, now),
            data_age_seconds=self.data_age(),
        )

    def stream_event(self) -> StreamEvent:
        now = datetime.now(UTC)
        summary = self._summary.sample.value if self._summary.sample is not None else None
        hubs = self._hub_items(self._hubs.require("delivery").items, now) if self._hubs.sample is not None else []
        delays = self._delays.value_or(Delays(items=[], threshold_minutes=self.settings.shipment_delay_minutes))
        stock = self._stock.require("inventory").items if self._stock.sample is not None else []
        return StreamEvent(
            data_age_seconds=self.data_age(), stale_after_seconds=self.settings.dashboard_stale_after_seconds,
            hubs=hubs, delays=delays.items, stream=self.progress(now),
            alerts=self._alerts(self._stock_tension(stock, summary), hubs, delays, summary, now),
        )
