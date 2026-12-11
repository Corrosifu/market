"""Meilleures ventes : classement en base, puis titres du catalogue en un seul appel (dégradation douce)."""

import logging
from datetime import UTC, datetime

from market_order.application.ports import Catalog, Orders
from market_order.domain.models import CatalogUnavailable

logger = logging.getLogger(__name__)


async def best_sellers(
    orders: Orders, catalog: Catalog, limit: int, days: int, *, synthetic_data: bool,
) -> dict[str, object]:
    ranking = await orders.best_sellers(limit, days)
    titles: dict[str, str] = {}
    if ranking:
        try:
            titles = await catalog.titles(tuple(sku for sku, _ in ranking))
        except CatalogUnavailable:
            # Le classement reste utile sans les titres : jamais de 5xx pour une dépendance d'affichage.
            logger.warning("titres du catalogue indisponibles ; classement servi sans titres", exc_info=True)
    return {
        "window_days": days,
        "generated_at": datetime.now(UTC),
        "synthetic_data": synthetic_data,
        "items": [
            {"rank": rank, "sku": sku, "units_sold": units, "title": titles.get(sku)}
            for rank, (sku, units) in enumerate(ranking, start=1)
        ],
    }
