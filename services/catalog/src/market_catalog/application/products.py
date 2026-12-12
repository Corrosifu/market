"""Cas d'usage du catalogue : lister les produits, publier un produit avec son offre et son stock."""
from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol

from market_catalog.domain.model import (
    MAX_INITIAL_STOCK,
    InvalidRequest,
    NotASeller,
    Offer,
    Product,
    ProductConflict,
    ProductCreationFailed,
    ProductFields,
    ProductManagementUnavailable,
    ProductRejected,
    ProductStatus,
    Seller,
    StockDeletionConflict,
    Unauthenticated,
    UnknownCategory,
    UnknownProduct,
    UnknownSeller,
    check_attributes,
    check_category,
    check_page_size,
    price_in_cents,
)
from market_catalog.settings import MAX_ATTRIBUTE_DEPTH, MAX_PRICE_BATCH_SIZE, MAX_SEARCH_TERMS, MAX_SKU_LENGTH
from market_common.roles import CATALOG_WRITERS, has_role

logger = logging.getLogger(__name__)


class CatalogRepository(Protocol):
    def product_write_lock(self, product_id: str) -> AbstractAsyncContextManager[None]: ...

    async def list_products(
        self, *, category: str | None, first: int, include_archived: bool = False, q: str | None = None,
    ) -> list[Product]: ...

    async def list_promoted_products(
        self, *, category: str | None, first: int, now: datetime,
    ) -> list[Product]: ...

    async def find_product(self, product_id: str, *, include_archived: bool) -> Product | None: ...

    async def products_by_skus(self, skus: Sequence[str]) -> dict[str, Product]: ...

    async def products_by_ids(self, ids: Sequence[str]) -> dict[str, Product]: ...

    async def offers_by_product_ids(self, product_ids: Sequence[str]) -> dict[str, Offer]: ...

    async def gbp_offers_by_ids(self, ids: Sequence[str]) -> dict[str, Offer]: ...

    async def insert_product(self, product: Product) -> None: ...

    async def insert_offer(self, offer: Offer) -> None: ...

    async def update_product_fields(self, product_id: str, fields: ProductFields) -> Product: ...

    async def set_gbp_price(self, product: Product, cents: int, now: datetime) -> None: ...

    async def set_product_status(self, product_id: str, status: ProductStatus) -> None: ...

    async def delete_product(self, product_id: str) -> None: ...

    async def begin_product_deletion(self, product_id: str) -> Product: ...

    async def cancel_product_deletion(self, product_id: str) -> None: ...

    async def delete_product_offers(self, product_id: str) -> None: ...

    async def delete_offer(self, offer_id: str) -> None: ...

    async def find_seller(self, seller_id: str) -> Seller | None: ...

    async def sellers_by_ids(self, seller_ids: Sequence[str]) -> list[Seller | None]: ...


class CatalogInventory(Protocol):
    async def put_stock(self, sku: str, available: int, seller_id: str) -> None: ...

    async def delete_stock(self, sku: str) -> None: ...

    async def stock_by_sku(self, skus: list[str]) -> dict[str, int] | None: ...


class Availability(StrEnum):
    available = "available"
    low = "low"
    out_of_stock = "out_of_stock"


@dataclass(frozen=True)
class StockStatus:
    in_stock: bool | None = None
    availability: Availability | None = None


def _stock_status(available: int, low_stock_threshold: int) -> StockStatus:
    if available == 0:
        return StockStatus(False, Availability.out_of_stock)
    if available <= low_stock_threshold:
        return StockStatus(True, Availability.low)
    return StockStatus(True, Availability.available)


async def read_stock_statuses(
    inventory: CatalogInventory, skus: list[str], *, low_stock_threshold: int,
) -> dict[str, StockStatus]:
    if not skus:
        return {}
    quantities = await inventory.stock_by_sku(skus)
    if quantities is None:
        return dict.fromkeys(skus, StockStatus())
    # Un SKU absent d'une réponse valide donnait déjà in_stock=False.
    return {
        sku: _stock_status(quantities[sku], low_stock_threshold) if sku in quantities else StockStatus(in_stock=False)
        for sku in skus
    }


@dataclass(frozen=True)
class ProductView:
    product: Product
    offer: Offer | None
    stock: StockStatus

    @property
    def sku(self) -> str | None:
        return effective_sku(self.product.sku, self.offer)


def effective_sku(sku: str | None, offer: Offer | None) -> str | None:
    return offer.id if sku is None and offer is not None else sku


def product_image_url(key: str) -> str:
    return f"/images/{key}.webp"


@dataclass(frozen=True)
class ProductDraft:
    """Produit proposé par un vendeur, avant validation par le schéma de sa catégorie."""

    title: str
    category: str
    price_gbp: str
    initial_stock: int
    attributes: Mapping[str, Any] = field(default_factory=dict)
    description: str | None = None


@dataclass(frozen=True)
class ProductPatch:
    title: str | None = None
    category: str | None = None
    description: str | None = None
    replace_description: bool = False
    attributes: Mapping[str, Any] | None = None
    price_gbp: str | None = None


async def list_products(
    repo: CatalogRepository, *, category: str | None, first: int, max_page_size: int,
    include_archived: bool = False, role: str | None = None, user_id: str | None = None, q: str | None = None,
    promoted: bool = False, now: datetime | None = None,
) -> list[Product]:
    if include_archived and (not user_id or not has_role(role, CATALOG_WRITERS)):
        raise NotASeller("rôle insuffisant pour cette opération du catalogue")
    size = check_page_size(first, max_page_size)
    category = None if category is None else check_category(category)
    q = (q or "").strip() or None
    if promoted:
        # Produits actifs seulement (`include_archived` est sans effet) ; pas de recherche plein texte combinée.
        if q is not None:
            raise InvalidRequest("promoted ne se combine pas avec q", path="promoted")
        return await repo.list_promoted_products(category=category, first=size, now=now or datetime.now(UTC))
    if q is not None and len(re.findall(r"[^\W_]+", q)) > MAX_SEARCH_TERMS:
        raise InvalidRequest(f"q doit contenir au plus {MAX_SEARCH_TERMS} termes")
    return await repo.list_products(category=category, first=size, include_archived=include_archived, q=q)


async def get_product(
    repo: CatalogRepository, product_id: str, *, role: str | None, user_id: str | None,
) -> Product:
    product = await repo.find_product(product_id, include_archived=bool(user_id) and has_role(role, CATALOG_WRITERS))
    if product is None:
        raise UnknownProduct("produit inconnu")
    return product


async def product_views(
    repo: CatalogRepository, inventory: CatalogInventory, products: list[Product], *, low_stock_threshold: int,
) -> list[ProductView]:
    if not products:
        return []
    offers = await repo.offers_by_product_ids([p.id for p in products])
    product_skus = [effective_sku(p.sku, offers.get(p.id)) for p in products]
    skus = list(dict.fromkeys(sku for sku in product_skus if sku is not None))
    stock = await read_stock_statuses(inventory, skus, low_stock_threshold=low_stock_threshold)
    return [
        ProductView(p, offers.get(p.id), StockStatus() if sku is None else stock[sku])
        for p, sku in zip(products, product_skus, strict=True)
    ]


async def prices_by_sku(repo: CatalogRepository, skus: str) -> list[tuple[str, str, Offer]]:
    if skus.count(",") >= MAX_PRICE_BATCH_SIZE:
        raise InvalidRequest(f"skus doit contenir au plus {MAX_PRICE_BATCH_SIZE} SKU")
    values = [sku.strip() for sku in skus.split(",")]
    if any(not sku or len(sku) > MAX_SKU_LENGTH or "\x00" in sku for sku in values):
        raise InvalidRequest(f"chaque SKU doit contenir entre 1 et {MAX_SKU_LENGTH} caractères valides")
    keys = list(dict.fromkeys(values))
    products = await repo.products_by_skus(keys)
    offers = await repo.offers_by_product_ids([product.id for product in products.values()]) if products else {}
    missing = [sku for sku in keys if sku not in products]
    direct_offers = await repo.gbp_offers_by_ids(missing) if missing else {}
    offer_products = await repo.products_by_ids(list({offer.product_id for offer in direct_offers.values()})) \
        if direct_offers else {}

    prices = []
    for sku in keys:
        product = products.get(sku)
        if product is not None:
            offer = offers.get(product.id)
        else:
            offer = direct_offers.get(sku)
            product = offer_products.get(offer.product_id) if offer is not None else None
        if product is not None and offer is not None:
            prices.append((sku, product.title, offer))
    return prices


def require_catalog_writer(role: str | None, user_id: str | None) -> str:
    if not role or not user_id:
        raise Unauthenticated("identité absente")
    if not has_role(role, CATALOG_WRITERS):
        raise NotASeller("rôle insuffisant pour cette opération du catalogue")
    return user_id


async def update_product(
    repo: CatalogRepository, inventory: CatalogInventory, product_id: str, patch: ProductPatch, *,
    role: str | None, user_id: str | None, categories: frozenset[str], now: datetime, low_stock_threshold: int,
) -> ProductView:
    require_catalog_writer(role, user_id)
    changes: ProductFields = {}
    if patch.title is not None:
        changes["title"] = patch.title
    if patch.category is not None:
        category = check_category(patch.category)
        if category not in categories:
            raise UnknownCategory(f"catégorie sans schéma : {category}")
        changes["category"] = category
    if patch.attributes is not None:
        check_attributes(patch.attributes, MAX_ATTRIBUTE_DEPTH)
        changes["attributes"] = dict(patch.attributes)
    if patch.replace_description:
        changes["description"] = patch.description
    cents = None if patch.price_gbp is None else price_in_cents(patch.price_gbp)
    async with repo.product_write_lock(product_id):
        product = await get_product(repo, product_id, role=role, user_id=user_id)
        if product.deletion_previous_status is not None:
            raise UnknownProduct("produit inconnu")
        if changes:
            # MongoDB valide ensemble la catégorie et les attributs, y compris ceux conservés par le PATCH.
            product = await repo.update_product_fields(product.id, changes)
        if cents is not None:
            await repo.set_gbp_price(product, cents, now)
        view, = await product_views(repo, inventory, [product], low_stock_threshold=low_stock_threshold)
        return view


async def change_product_status(
    repo: CatalogRepository, inventory: CatalogInventory, product_id: str, status: ProductStatus, *,
    role: str | None, user_id: str | None,
) -> Product:
    require_catalog_writer(role, user_id)
    async with repo.product_write_lock(product_id):
        product = await get_product(repo, product_id, role=role, user_id=user_id)
        if product.deletion_previous_status is not None:
            raise ProductConflict("suppression en cours pour ce produit")
        if status == "active" and product.sku is not None:
            stock = await inventory.stock_by_sku([product.sku])
            if stock is None:
                raise ProductManagementUnavailable("inventaire indisponible")
            if product.sku not in stock:
                raise ProductConflict("aucune ligne de stock pour ce produit")
        if product.status != status:
            await repo.set_product_status(product.id, status)
        return replace(product, status=status)


async def delete_product(
    repo: CatalogRepository, inventory: CatalogInventory, product_id: str, *,
    role: str | None, user_id: str | None,
) -> None:
    require_catalog_writer(role, user_id)
    async with repo.product_write_lock(product_id):
        product = await repo.begin_product_deletion(product_id)
        if product.sku is not None:
            try:
                await inventory.delete_stock(product.sku)
            except StockDeletionConflict as err:
                await repo.cancel_product_deletion(product.id)
                raise ProductConflict("Ce produit a déjà été commandé, archivez-le plutôt.") from err
            except Exception as err:
                # Un délai dépassé peut cacher un DELETE réussi. Le produit reste masqué jusqu'à la reprise.
                logger.warning("suppression du stock %s non confirmée", product.sku, exc_info=True)
                raise ProductManagementUnavailable("suppression du stock indisponible") from err
        await repo.delete_product_offers(product.id)
        await repo.delete_product(product.id)


async def create_product(
    repo: CatalogRepository, inventory: CatalogInventory, draft: ProductDraft, *,
    role: str | None, user_id: str | None, categories: frozenset[str], now: datetime, low_stock_threshold: int,
) -> ProductView:
    seller_id = require_catalog_writer(role, user_id)
    category = check_category(draft.category)
    if category not in categories:
        raise UnknownCategory(f"catégorie sans schéma : {category}")
    check_attributes(draft.attributes, MAX_ATTRIBUTE_DEPTH)
    cents = price_in_cents(draft.price_gbp)
    if type(draft.initial_stock) is not int or not 0 <= draft.initial_stock <= MAX_INITIAL_STOCK:
        raise InvalidRequest(f"initial_stock doit être un entier entre 0 et {MAX_INITIAL_STOCK}", path="initial_stock")
    try:
        seller = await repo.find_seller(seller_id)
    except Exception as err:
        logger.warning("recherche du vendeur %s impossible", seller_id, exc_info=True)
        raise ProductCreationFailed("création du produit indisponible") from err
    if seller is None:
        raise UnknownSeller("aucun vendeur ne correspond à cet utilisateur")

    product_uuid = uuid.uuid4()
    sku = "SKU-" + product_uuid.hex[:12].upper()
    product = Product(id=str(product_uuid), title=draft.title, category=category, seller_id=seller.id,
                      created_at=now, attributes=dict(draft.attributes), description=draft.description,
                      sku=sku, status="inactive")
    offer = Offer(id=str(uuid.uuid4()), product_id=product.id, seller_id=seller.id,
                  price_cents=cents, currency="GBP", created_at=now)
    async with repo.product_write_lock(product.id):
        await _publish_product(repo, inventory, product, offer, sku, draft.initial_stock)
    stock = _stock_status(draft.initial_stock, low_stock_threshold)
    return ProductView(replace(product, status="active"), offer, stock)


async def _publish_product(
    repo: CatalogRepository, inventory: CatalogInventory, product: Product, offer: Offer, sku: str, initial_stock: int,
) -> None:
    try:
        await repo.insert_product(product)
    except (InvalidRequest, ProductRejected, ProductCreationFailed):
        raise
    except Exception as err:
        await _compensate_creation(repo, inventory, product.id, offer.id, sku,
                                  sku_registered=False, activation_attempted=False)
        raise ProductCreationFailed("création du produit indisponible") from err

    activation_attempted = False
    try:
        await repo.insert_offer(offer)
        await inventory.put_stock(sku, initial_stock, product.seller_id)
        activation_attempted = True
        await repo.set_product_status(product.id, "active")
    except Exception as err:
        logger.warning("création du produit %s interrompue", product.id, exc_info=True)
        await _compensate_creation(repo, inventory, product.id, offer.id, sku,
                                  sku_registered=True, activation_attempted=activation_attempted)
        raise ProductCreationFailed("création du produit indisponible") from err

async def _compensate_creation(
    repo: CatalogRepository, inventory: CatalogInventory, product_id: str, offer_id: str, sku: str, *,
    sku_registered: bool, activation_attempted: bool,
) -> None:
    # Une activation peut avoir abouti malgré une réponse MongoDB perdue.
    can_delete_stock = sku_registered
    if activation_attempted:
        try:
            await repo.set_product_status(product_id, "inactive")
        except Exception:
            can_delete_stock = False
            logger.exception("impossible de masquer le produit %s avant de retirer son stock", product_id)
    if can_delete_stock:
        try:
            await inventory.delete_stock(sku)
        except Exception:
            logger.exception("impossible de retirer le stock %s", sku)
    try:
        await repo.delete_product(product_id)
    except Exception:
        logger.exception("impossible de supprimer le produit %s", product_id)
    else:
        if sku_registered and not can_delete_stock:
            try:
                await inventory.delete_stock(sku)
            except Exception:
                logger.exception("impossible de retirer le stock %s", sku)
    try:
        await repo.delete_offer(offer_id)
    except Exception:
        logger.exception("impossible de supprimer l'offre %s", offer_id)
