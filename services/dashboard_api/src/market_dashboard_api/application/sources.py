import logging
from collections.abc import Iterable
from itertools import batched

from market_dashboard_api.adapters.http import HttpSource, SourceUnavailable
from market_dashboard_api.models import (
    Delays,
    HourlyOrders,
    Items,
    Money,
    OrderLine,
    OrderStatus,
    Page,
    ShipmentState,
    StockItem,
)
from pydantic import AwareDatetime, BaseModel, Field

logger = logging.getLogger(__name__)

INVENTORY_PAGE_SIZE = 100
CATALOG_BATCH_SIZE = 50
CATALOG_SKU_MAX_LENGTH = 64


class Summary(BaseModel):
    orders_total: int
    orders_today: int
    revenue_gbp: Money
    hourly: list[HourlyOrders]
    payment_failure_rate_percent: float | None
    units_per_hour_by_sku: dict[str, float]
    sales_window_hours: int = Field(ge=1)


class Order(BaseModel):
    id: str
    status: OrderStatus
    total_gbp: Money
    created_at: AwareDatetime
    customer_id: str = Field(min_length=1, repr=False)
    lines: list[OrderLine]


class OrderShipment(BaseModel):
    order_id: str
    state: ShipmentState


class HubCapacity(BaseModel):
    hub_id: str
    capacity: int = Field(gt=0)
    held: int = Field(ge=0)


class InventoryItem(BaseModel):
    sku: str
    available: int = Field(ge=0)
    reserved: int = Field(ge=0)


class CatalogTitle(BaseModel):
    sku: str
    title: str


async def read_delays(delivery: HttpSource, threshold: int) -> Delays:
    return await delivery.read("/v1/shipments/delays", Delays, threshold_minutes=threshold)


async def read_stock(inventory: HttpSource, catalog: HttpSource) -> Page[StockItem]:
    stocks: dict[str, InventoryItem] = {}
    offset = 0
    while True:
        page = await inventory.read("/v1/inventory", Page[InventoryItem], limit=INVENTORY_PAGE_SIZE, offset=offset)
        stocks.update((item.sku, item) for item in page.items)
        offset += len(page.items)
        if offset >= page.total:
            break
        if not page.items:
            raise SourceUnavailable("inventory")

    titles = await read_titles(catalog, stocks)
    items = [
        StockItem(sku=sku, title=titles.get(sku, sku), available=stock.available, reserved=stock.reserved)
        for sku, stock in stocks.items()
    ]
    return Page[StockItem](items=items, total=len(items))


async def read_titles(catalog: HttpSource, skus: Iterable[str]) -> dict[str, str]:
    titles: dict[str, str] = {}
    catalog_skus = (sku for sku in dict.fromkeys(skus)
                    if len(sku) <= CATALOG_SKU_MAX_LENGTH and "," not in sku and sku.strip())
    for batch in batched(catalog_skus, CATALOG_BATCH_SIZE):
        try:
            response = await catalog.read("/v1/catalog/prices", Items[CatalogTitle], skus=",".join(batch))
        except SourceUnavailable:
            logger.warning("titres du catalogue indisponibles, utilisation des SKU")
            break
        titles.update((item.sku, item.title) for item in response.items)
    return titles
