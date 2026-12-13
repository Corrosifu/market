"""Titres des produits d'une commande : lus dans le catalogue en un seul appel (dégradation douce)."""

import logging

from market_order.application.ports import Catalog
from market_order.domain.models import CatalogUnavailable

logger = logging.getLogger(__name__)


async def with_titles(order: dict[str, object], catalog: Catalog) -> dict[str, object]:
    lines = order.get("lines")
    if not isinstance(lines, list) or not lines:
        return order
    titles: dict[str, str] = {}
    try:
        titles = await catalog.titles(tuple(str(line["sku"]) for line in lines))
    except CatalogUnavailable:
        # Le suivi reste utile sans les titres : jamais de 5xx pour une donnée d'affichage.
        logger.warning("titres du catalogue indisponibles ; commande servie sans titres", exc_info=True)
    return {**order, "lines": [{**line, "title": titles.get(str(line["sku"]))} for line in lines]}
