"""Cas d'usage du catalogue contre un dépôt en mémoire : droits, bornes et entrées refusés avant toute écriture."""
from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from market_catalog.application.products import ProductDraft, create_product, list_products
from market_catalog.domain.model import (
    InvalidRequest,
    NotASeller,
    Offer,
    Product,
    ProductCreationFailed,
    ProductStatus,
    Seller,
    Unauthenticated,
    UnknownCategory,
    UnknownSeller,
)
from market_catalog.main import create_app
from market_catalog.settings import CatalogSettings
from market_common.roles import Role
from pydantic import SecretStr

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 11, 15, tzinfo=UTC)
SELLER = Seller(id="7f1b6a52-0000-5000-8000-000000000001", name="Boutique")
CATEGORIES = frozenset({"books", "electronics"})


class InMemoryCatalog:
    def __init__(self) -> None:
        self.products: list[Product] = []
        self.offers: list[Offer] = []
        self.sellers = {SELLER.id: SELLER}
        self.list_calls: list[tuple[str | None, int, bool]] = []
        self.locks: dict[str, asyncio.Lock] = {}

    def product_write_lock(self, product_id: str) -> asyncio.Lock:
        return self.locks.setdefault(product_id, asyncio.Lock())

    async def list_products(
        self, *, category: str | None, first: int, include_archived: bool = False, q: str | None = None,
    ) -> list[Product]:
        self.list_calls.append((category, first, include_archived))
        return [p for p in self.products if (category is None or p.category == category)
                and (include_archived or p.status != "inactive")][:first]

    async def find_product(self, product_id: str, *, include_archived: bool) -> Product | None:
        return next((p for p in self.products if p.id == product_id
                     and (include_archived or p.status != "inactive")), None)

    async def offers_by_product_ids(self, product_ids: Sequence[str]) -> dict[str, Offer]:
        offers: dict[str, Offer] = {}
        for offer in sorted(self.offers, key=lambda offer: offer.id):
            if offer.currency == "GBP" and offer.product_id in product_ids:
                offers.setdefault(offer.product_id, offer)
        return offers

    async def products_by_skus(self, skus: Sequence[str]) -> dict[str, Product]:
        return {p.sku: p for p in self.products if p.sku is not None and p.sku in skus}

    async def products_by_ids(self, ids: Sequence[str]) -> dict[str, Product]:
        return {p.id: p for p in self.products if p.id in ids}

    async def gbp_offers_by_ids(self, ids: Sequence[str]) -> dict[str, Offer]:
        return {offer.id: offer for offer in self.offers if offer.id in ids and offer.currency == "GBP"}

    async def insert_product(self, product: Product) -> None:
        self.products.append(product)

    async def insert_offer(self, offer: Offer) -> None:
        self.offers.append(offer)

    async def set_product_status(self, product_id: str, status: ProductStatus) -> None:
        product, = self.products
        assert product.id == product_id
        self.products[:] = [replace(product, status=status)]

    async def delete_product(self, product_id: str) -> None:
        self.products[:] = [p for p in self.products if p.id != product_id]

    async def delete_offer(self, offer_id: str) -> None:
        self.offers[:] = [offer for offer in self.offers if offer.id != offer_id]

    async def find_seller(self, seller_id: str) -> Seller | None:
        return self.sellers.get(seller_id)

    async def sellers_by_ids(self, seller_ids: Sequence[str]) -> list[Seller | None]:
        return [self.sellers.get(i) for i in seller_ids]


class InventoryStub:
    def __init__(self, repo: InMemoryCatalog) -> None:
        self.repo = repo
        self.stock: dict[str, tuple[int, str]] = {}

    async def put_stock(self, sku: str, available: int, seller_id: str) -> None:
        product, = self.repo.products
        offer, = self.repo.offers
        assert product.status == "inactive" and product.sku == sku and offer.product_id == product.id
        self.stock[sku] = (available, seller_id)

    async def delete_stock(self, sku: str) -> None:
        self.stock.pop(sku, None)

    async def stock_by_sku(self, skus: list[str]) -> dict[str, int]:
        return {sku: self.stock[sku][0] for sku in skus if sku in self.stock}


@pytest.fixture
def availability_repo() -> InMemoryCatalog:
    repo = InMemoryCatalog()
    repo.products = [
        Product(id=sku, title=sku, category="books", seller_id=SELLER.id, created_at=NOW, attributes={}, sku=sku)
        for sku in ("normal", "low", "empty", "missing")
    ]
    return repo


@pytest.fixture
def availability_client(
    monkeypatch: pytest.MonkeyPatch, availability_repo: InMemoryCatalog,
) -> tuple[TestClient, AsyncMock]:
    monkeypatch.setenv("LOW_STOCK_THRESHOLD", "2")
    settings = CatalogSettings(mongo_url=SecretStr("mongodb://unused.invalid/catalog"), environment="test")
    app = create_app(settings)
    app.state.catalog = availability_repo
    app.state.inventory.stock_by_sku = AsyncMock(return_value={"normal": 3, "low": 2, "empty": 0})
    return TestClient(app), app.state.inventory.stock_by_sku


def test_public_availability_uses_configured_threshold_in_rest_and_graphql(
    availability_client: tuple[TestClient, AsyncMock],
) -> None:
    client, stock = availability_client
    expected = [("available", True), ("low", True), ("out_of_stock", False), (None, False)]
    response = client.get("/v1/catalog/products")
    assert response.status_code == 200
    items = response.json()["items"]
    assert [(item["availability"], item["in_stock"]) for item in items] == expected
    assert all(set(item) == {
        "id", "title", "category", "seller_id", "description", "attributes", "sku", "price", "status",
        "in_stock", "availability", "images",
    } for item in items)
    stock.assert_awaited_once_with(["normal", "low", "empty", "missing"])
    stock.reset_mock()

    body = client.post("/v1/catalog/graphql", json={"query": "{ products { availability inStock } }"}).json()
    assert body == {"data": {"products": [
        {"availability": availability, "inStock": in_stock} for availability, in_stock in expected
    ]}}
    stock.assert_awaited_once_with(["normal", "low", "empty", "missing"])


def test_public_availability_is_unknown_during_inventory_outage(
    availability_client: tuple[TestClient, AsyncMock],
) -> None:
    client, stock = availability_client
    stock.return_value = None

    response = client.get("/v1/catalog/products/normal")
    assert response.status_code == 200
    assert response.json()["availability"] is response.json()["in_stock"] is None

    query = '{ product(id: "normal") { availability inStock } }'
    body = client.post("/v1/catalog/graphql", json={"query": query}).json()
    assert body == {"data": {"product": {"availability": None, "inStock": None}}}


@pytest.fixture
def demo_catalog(
    availability_client: tuple[TestClient, AsyncMock], availability_repo: InMemoryCatalog,
) -> tuple[TestClient, AsyncMock]:
    client, stock = availability_client
    repo = availability_repo
    repo.products = [repo.products[0]] + [
        Product(id=key, title=title, category="books", seller_id=SELLER.id, created_at=NOW, attributes={})
        for key, title in [("PRD_1", "Roman"), ("PRD_2", "Sans offre GBP")]
    ]
    repo.offers = [
        Offer(id=key, product_id=product_id, seller_id=SELLER.id, price_cents=cents, currency=currency, created_at=NOW)
        for key, product_id, cents, currency in [
            ("OFFER_SYN_2", "PRD_1", 900, "GBP"), ("OFFER_SYN_1", "PRD_1", 1250, "GBP"),
            ("OFFER_EUR", "PRD_2", 1500, "EUR"),
        ]
    ]
    stock.return_value = {"normal": 3, "OFFER_SYN_1": 2, "OFFER_SYN_2": 0}
    return client, stock


def test_demo_product_uses_its_selected_offer_for_sku_price_and_batched_stock(
    demo_catalog: tuple[TestClient, AsyncMock],
) -> None:
    client, stock = demo_catalog
    response = client.get("/v1/catalog/products")
    assert response.status_code == 200
    item = response.json()["items"][1]
    expected = {"sku": "OFFER_SYN_1", "price": {"amount": "12.50", "currency": "GBP"}, "availability": "low"}
    assert {key: item[key] for key in expected} == expected | {
        "price": {"amount": "12.50", "currency": "GBP", "list_amount": None, "discount_percent": None,
                  "promotion_ends_at": None},
    }
    stock.assert_awaited_once_with(["normal", "OFFER_SYN_1"])
    stock.reset_mock()

    query = "{ products { sku price { amount currency } availability } }"
    body = client.post("/v1/catalog/graphql", json={"query": query}).json()
    assert body["data"]["products"][1] == expected
    stock.assert_awaited_once_with(["normal", "OFFER_SYN_1"])


def test_batch_prices_resolve_the_requested_gbp_offer_id(demo_catalog: tuple[TestClient, AsyncMock]) -> None:
    client, _ = demo_catalog
    response = client.get("/v1/catalog/prices", params={"skus": "OFFER_SYN_2,OFFER_SYN_1,OFFER_EUR"},
                          headers={"X-User-Role": "service_account", "X-User-Id": "order"})
    assert response.status_code == 200
    assert response.json() == {"items": [
        {"sku": "OFFER_SYN_2", "title": "Roman", "amount": "9.00", "currency": "GBP",
         "list_amount": None, "discount_percent": None, "promotion_ends_at": None},
        {"sku": "OFFER_SYN_1", "title": "Roman", "amount": "12.50", "currency": "GBP",
         "list_amount": None, "discount_percent": None, "promotion_ends_at": None},
    ]}


def test_product_without_a_gbp_offer_or_sku_has_no_sku_price_or_availability(
    demo_catalog: tuple[TestClient, AsyncMock],
) -> None:
    client, _ = demo_catalog
    response = client.get("/v1/catalog/products/PRD_2")
    assert response.status_code == 200
    expected = dict.fromkeys(("sku", "price", "availability"))
    assert {key: response.json()[key] for key in expected} == expected

    query = '{ product(id: "PRD_2") { sku price { amount } availability } }'
    assert client.post("/v1/catalog/graphql", json={"query": query}).json() == {"data": {"product": expected}}


def draft(**overrides: Any) -> ProductDraft:
    fields: dict[str, Any] = {"title": "Les Misérables", "category": "books",
                              "attributes": {"author": "Hugo", "isbn": "9782070409189"},
                              "price_gbp": "12.50", "initial_stock": 5} | overrides
    return ProductDraft(**fields)


async def create(
    repo: InMemoryCatalog, role: str | None, user_id: str | None = SELLER.id,
    inventory: InventoryStub | None = None, **overrides: Any,
) -> Product:
    view = await create_product(
        repo, inventory or InventoryStub(repo), draft(**overrides), role=role, user_id=user_id,
        categories=CATEGORIES, now=NOW, low_stock_threshold=5,
    )
    return view.product


@pytest.mark.parametrize("role", [Role.SELLER, Role.CATALOG_MANAGER, Role.ADMIN])
async def test_writer_creates_active_product_with_offer_and_stock(role: Role) -> None:
    repo = InMemoryCatalog()
    inventory = InventoryStub(repo)

    created = await create(repo, role, inventory=inventory)

    assert repo.products == [created]
    assert created.status == "active"
    assert created.sku == "SKU-" + created.id.replace("-", "")[:12].upper()
    assert inventory.stock == {created.sku: (5, SELLER.id)}
    [offer] = repo.offers
    assert (offer.product_id, offer.seller_id) == (created.id, SELLER.id)
    assert (offer.price_cents, offer.currency) == (1250, "GBP")
    assert (created.seller_id, created.category, created.created_at) == (SELLER.id, "books", NOW)


@pytest.mark.parametrize("role", [
    Role.CUSTOMER, Role.CLIENT, Role.OPS, Role.ANALYST,
    Role.LOGISTICS, Role.SERVICE_ACCOUNT, "SELLER", "seller ",
])
async def test_creation_is_refused_outside_the_seller_role(role: str | None) -> None:
    repo = InMemoryCatalog()

    with pytest.raises(NotASeller):
        await create(repo, role)

    assert repo.products == []


@pytest.mark.parametrize(("role", "user_id"), [(None, SELLER.id), ("", SELLER.id), (Role.SELLER, None)])
async def test_creation_requires_an_authenticated_identity(role: str | None, user_id: str | None) -> None:
    repo = InMemoryCatalog()

    with pytest.raises(Unauthenticated):
        await create(repo, role, user_id=user_id)

    assert repo.products == []


@pytest.mark.parametrize("user_id", ["unknown-user"])
async def test_creation_is_refused_without_a_matching_seller(user_id: str | None) -> None:
    repo = InMemoryCatalog()

    with pytest.raises(UnknownSeller):
        await create(repo, "seller", user_id=user_id)

    assert repo.products == []


async def test_creation_in_a_category_without_schema_is_refused() -> None:
    repo = InMemoryCatalog()

    with pytest.raises(UnknownCategory):
        await create(repo, "seller", category="toys")

    assert repo.products == []


@pytest.mark.parametrize("attributes", [
    {"$where": "sleep(1000)"},
    {"author": {"$ne": None}},
    {"a.b": 1},
    {"tags": [{"$gt": ""}]},
    {"n": 2**64},
    {"n": {"a": {"b": {"c": {"d": 1}}}}},
    {"n": [[[[1]]]]},
])
async def test_unstorable_or_operator_shaped_attributes_are_refused(attributes: dict[str, Any]) -> None:
    repo = InMemoryCatalog()

    with pytest.raises(InvalidRequest):
        await create(repo, "seller", attributes=attributes)

    assert repo.products == []


@pytest.mark.parametrize("first", [0, -1, 51, 10_000, True])
async def test_page_size_outside_the_bound_is_refused(first: int) -> None:
    repo = InMemoryCatalog()

    with pytest.raises(InvalidRequest):
        await list_products(repo, category=None, first=first, max_page_size=50)

    assert repo.list_calls == []


@pytest.mark.parametrize("category", ['{"$ne": null}', "$where", "Books", "", "a" * 65])
async def test_malformed_category_filter_is_refused(category: str) -> None:
    repo = InMemoryCatalog()

    with pytest.raises(InvalidRequest):
        await list_products(repo, category=category, first=10, max_page_size=50)

    assert repo.list_calls == []


async def test_listing_forwards_a_plain_category_and_the_bounded_size() -> None:
    repo = InMemoryCatalog()

    await list_products(repo, category="books", first=50, max_page_size=50)

    assert repo.list_calls == [("books", 50, False)]



@pytest.mark.parametrize("delete_fails", [False, True])
async def test_failed_stock_write_compensates_even_when_delete_fails(delete_fails: bool) -> None:
    repo = InMemoryCatalog()

    class FailingInventory(InventoryStub):
        async def put_stock(self, sku: str, available: int, seller_id: str) -> None:
            await super().put_stock(sku, available, seller_id)
            raise RuntimeError("accusé de réception perdu")

        async def delete_stock(self, sku: str) -> None:
            assert self.repo.products and self.repo.offers
            if delete_fails:
                raise RuntimeError("inventaire indisponible")
            await super().delete_stock(sku)

    inventory = FailingInventory(repo)
    with pytest.raises(ProductCreationFailed):
        await create(repo, Role.ADMIN, inventory=inventory)

    assert not repo.products and not repo.offers
    assert bool(inventory.stock) is delete_fails



async def test_stock_is_removed_only_after_hiding_an_uncertain_activation() -> None:
    class UncertainCatalog(InMemoryCatalog):
        async def set_product_status(self, product_id: str, status: ProductStatus) -> None:
            await super().set_product_status(product_id, status)
            if status == "active":
                raise RuntimeError("accusé de réception perdu")

    class VisibilityCheckingInventory(InventoryStub):
        async def delete_stock(self, sku: str) -> None:
            assert all(p.status == "inactive" for p in self.repo.products)
            await super().delete_stock(sku)

    repo = UncertainCatalog()
    inventory = VisibilityCheckingInventory(repo)
    with pytest.raises(ProductCreationFailed):
        await create(repo, Role.ADMIN, inventory=inventory)

    assert not inventory.stock and not repo.products and not repo.offers



async def test_failed_offer_write_still_attempts_stock_and_mongo_cleanup() -> None:
    class UncertainOfferCatalog(InMemoryCatalog):
        async def insert_offer(self, offer: Offer) -> None:
            await super().insert_offer(offer)
            raise RuntimeError("accusé de réception perdu")

    deleted_skus: list[str] = []

    class UnusedStock(InventoryStub):
        async def put_stock(self, sku: str, available: int, seller_id: str) -> None:
            pytest.fail("le PUT ne doit pas être appelé sans offre confirmée")

        async def delete_stock(self, sku: str) -> None:
            [product] = self.repo.products
            assert product.sku == sku and product.status == "inactive" and self.repo.offers
            deleted_skus.append(sku)

    repo = UncertainOfferCatalog()
    with pytest.raises(ProductCreationFailed):
        await create(repo, Role.ADMIN, inventory=UnusedStock(repo))

    assert len(deleted_skus) == 1
    assert not repo.products and not repo.offers
