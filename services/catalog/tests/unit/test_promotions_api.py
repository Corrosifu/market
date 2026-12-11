"""Promotion en pourcentage : cas d'usage, REST et GraphQL contre un dépôt en mémoire (ni MongoDB ni Docker)."""
from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from market_catalog.application.promotions import clear_promotion, set_promotion
from market_catalog.domain.model import (
    InvalidRequest,
    NotASeller,
    Offer,
    Product,
    ProductConflict,
    Unauthenticated,
    UnknownProduct,
)
from market_catalog.domain.promotion import Promotion
from market_catalog.main import create_app
from market_catalog.settings import CatalogSettings
from market_common.roles import Role
from pydantic import SecretStr

pytestmark = pytest.mark.anyio

NOW = datetime.now(UTC)
HOUR = timedelta(hours=1)
CREATED = datetime(2026, 11, 15, tzinfo=UTC)
WRITER = {"X-User-Role": Role.CATALOG_MANAGER, "X-User-Id": "manager"}
INTERNAL = {"X-User-Role": Role.SERVICE_ACCOUNT, "X-User-Id": "order"}
PROMOTION_PATH = "/v1/catalog/products/PRD_1/promotion"


class PromotionCatalog:
    """Deux produits avec offre GBP à 12,50 (PRD_1, SKU-1) et à 8,00 (PRD_3), un produit sans offre GBP (PRD_2)."""

    def __init__(self) -> None:
        def product(key: str, sku: str | None) -> Product:
            return Product(id=key, title=f"Titre {key}", category="books", seller_id="s1", created_at=CREATED,
                           sku=sku)

        self.products = {
            p.id: p for p in (product("PRD_1", "SKU-1"), product("PRD_2", None), product("PRD_3", "SKU-3"))
        }
        self.offers = {
            "PRD_1": Offer(id="O1", product_id="PRD_1", seller_id="s1", price_cents=1250, currency="GBP",
                           created_at=CREATED),
            "PRD_3": Offer(id="O3", product_id="PRD_3", seller_id="s1", price_cents=800, currency="GBP",
                           created_at=CREATED),
        }
        self.locks: dict[str, asyncio.Lock] = {}

    def product_write_lock(self, product_id: str) -> asyncio.Lock:
        return self.locks.setdefault(product_id, asyncio.Lock())

    async def find_product(self, product_id: str, *, include_archived: bool) -> Product | None:
        return self.products.get(product_id)

    async def offers_by_product_ids(self, product_ids: Sequence[str]) -> dict[str, Offer]:
        return {key: offer for key, offer in self.offers.items() if key in product_ids}

    async def set_gbp_promotion(self, product_id: str, promotion: Promotion | None) -> bool:
        offer = self.offers.get(product_id)
        if offer is not None:
            self.offers[product_id] = replace(offer, promotion=promotion)
        return offer is not None

    # Lectures du catalogue utilisées par les routes de lecture.
    async def list_products(self, *, category: str | None, first: int, include_archived: bool = False,
                            q: str | None = None) -> list[Product]:
        return list(self.products.values())

    async def products_by_skus(self, skus: Sequence[str]) -> dict[str, Product]:
        return {p.sku: p for p in self.products.values() if p.sku is not None and p.sku in skus}

    async def gbp_offers_by_ids(self, ids: Sequence[str]) -> dict[str, Offer]:
        return {}

    async def products_by_ids(self, ids: Sequence[str]) -> dict[str, Product]:
        return {key: p for key, p in self.products.items() if key in ids}

    async def sellers_by_ids(self, seller_ids: Sequence[str]) -> list[None]:
        return [None for _ in seller_ids]


@pytest.fixture
def repo() -> PromotionCatalog:
    return PromotionCatalog()


@pytest.fixture
def client(repo: PromotionCatalog) -> TestClient:
    app = create_app(CatalogSettings(mongo_url=SecretStr("mongodb://unused.invalid/catalog"), environment="test"))
    app.state.catalog = repo
    app.state.inventory.stock_by_sku = AsyncMock(return_value={"SKU-1": 5, "SKU-3": 5})
    return TestClient(app)


def active(percent: int = 20) -> Promotion:
    return Promotion(percent=percent, starts_at=NOW - HOUR, ends_at=NOW + HOUR)


def put_body(percent: Any = 20, starts_at: datetime = NOW - HOUR, ends_at: datetime = NOW + HOUR) -> dict[str, Any]:
    return {"percent": percent, "starts_at": starts_at.isoformat(), "ends_at": ends_at.isoformat()}


# --- Cas d'usage -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("role", [Role.SELLER, Role.CATALOG_MANAGER, Role.ADMIN])
async def test_any_catalog_writer_sets_then_clears_a_promotion_on_any_product(
    repo: PromotionCatalog, role: Role,
) -> None:
    # ADR 0005 : pas de contrôle de propriété, le vendeur "other" gère aussi le produit du vendeur "s1".
    offer = await set_promotion(repo, "PRD_1", 20, NOW - HOUR, NOW + HOUR, role=role, user_id="other")

    assert offer.promotion == active(20)
    assert repo.offers["PRD_1"].promotion == active(20)

    await clear_promotion(repo, "PRD_1", role=role, user_id="other")
    await clear_promotion(repo, "PRD_1", role=role, user_id="other")  # idempotent
    assert repo.offers["PRD_1"].promotion is None


@pytest.mark.parametrize(("role", "user_id", "product_id", "percent", "error"), [
    (Role.CUSTOMER, "u", "PRD_1", 20, NotASeller),
    (None, None, "PRD_1", 20, Unauthenticated),
    (Role.ADMIN, "u", "absent", 20, UnknownProduct),
    (Role.ADMIN, "u", "PRD_2", 20, ProductConflict),
    (Role.ADMIN, "u", "PRD_1", 91, InvalidRequest),
])
async def test_set_promotion_refuses_without_storing(
    repo: PromotionCatalog, role: str | None, user_id: str | None, product_id: str, percent: int,
    error: type[Exception],
) -> None:
    with pytest.raises(error):
        await set_promotion(repo, product_id, percent, NOW - HOUR, NOW + HOUR, role=role, user_id=user_id)

    assert all(offer.promotion is None for offer in repo.offers.values())


async def test_clear_promotion_refuses_unknown_product_and_customer(repo: PromotionCatalog) -> None:
    with pytest.raises(UnknownProduct):
        await clear_promotion(repo, "absent", role=Role.ADMIN, user_id="u")
    with pytest.raises(NotASeller):
        await clear_promotion(repo, "PRD_1", role=Role.CUSTOMER, user_id="u")


# --- REST ------------------------------------------------------------------------------------------------------

def test_discounted_amount_is_the_same_in_list_detail_and_batch_prices(
    client: TestClient, repo: PromotionCatalog,
) -> None:
    repo.offers["PRD_1"] = replace(repo.offers["PRD_1"], promotion=active(20))
    expected = {"amount": "10.00", "currency": "GBP", "list_amount": "12.50", "discount_percent": 20,
                "promotion_ends_at": (NOW + HOUR).isoformat().replace("+00:00", "Z")}

    listed = next(item for item in client.get("/v1/catalog/products").json()["items"] if item["id"] == "PRD_1")
    detail = client.get("/v1/catalog/products/PRD_1").json()
    batch = client.get("/v1/catalog/prices", params={"skus": "SKU-1,SKU-3"}, headers=INTERNAL).json()["items"]

    assert listed["price"] == detail["price"] == expected
    assert batch[0] == {"sku": "SKU-1", "title": "Titre PRD_1", **expected}
    # Un produit sans promotion garde son prix catalogue et trois champs nuls.
    assert batch[1] == {"sku": "SKU-3", "title": "Titre PRD_3", "amount": "8.00", "currency": "GBP",
                        "list_amount": None, "discount_percent": None, "promotion_ends_at": None}


def test_expired_or_not_started_promotion_leaves_the_catalog_price(client: TestClient, repo: PromotionCatalog) -> None:
    ended = Promotion(percent=50, starts_at=NOW - 2 * HOUR, ends_at=NOW - HOUR)
    repo.offers["PRD_1"] = replace(repo.offers["PRD_1"], promotion=ended)
    repo.offers["PRD_3"] = replace(repo.offers["PRD_3"], promotion=Promotion(50, NOW + HOUR, NOW + 2 * HOUR))

    prices = client.get("/v1/catalog/prices", params={"skus": "SKU-1,SKU-3"}, headers=INTERNAL).json()["items"]

    for item, amount in zip(prices, ("12.50", "8.00"), strict=True):
        assert (item["amount"], item["list_amount"], item["discount_percent"], item["promotion_ends_at"]) == (
            amount, None, None, None)
    assert client.get("/v1/catalog/products/PRD_1").json()["price"]["amount"] == "12.50"


def test_put_sets_the_promotion_and_delete_removes_it_idempotently(client: TestClient, repo: PromotionCatalog) -> None:
    response = client.put(PROMOTION_PATH, json=put_body(), headers=WRITER)

    assert response.status_code == 200, response.text
    assert response.json() == {"percent": 20, "starts_at": (NOW - HOUR).isoformat().replace("+00:00", "Z"),
                               "ends_at": (NOW + HOUR).isoformat().replace("+00:00", "Z"), "active": True}
    assert client.get("/v1/catalog/products/PRD_1").json()["price"]["amount"] == "10.00"

    assert client.delete(PROMOTION_PATH, headers=WRITER).status_code == 204
    assert client.delete(PROMOTION_PATH, headers=WRITER).status_code == 204
    assert client.get("/v1/catalog/products/PRD_1").json()["price"]["amount"] == "12.50"


def test_put_a_future_promotion_is_stored_but_not_yet_active(client: TestClient) -> None:
    response = client.put(PROMOTION_PATH, json=put_body(starts_at=NOW + HOUR, ends_at=NOW + 2 * HOUR), headers=WRITER)

    assert response.status_code == 200
    assert response.json()["active"] is False


@pytest.mark.parametrize(("method", "path", "body", "headers", "status"), [
    ("PUT", PROMOTION_PATH, "{", {}, 401),  # identité et rôle avant le corps, même illisible
    ("PUT", PROMOTION_PATH, "{", {"X-User-Role": Role.CUSTOMER, "X-User-Id": "u"}, 403),
    ("DELETE", PROMOTION_PATH, None, {}, 401),
    ("DELETE", PROMOTION_PATH, None, {"X-User-Role": Role.CUSTOMER, "X-User-Id": "u"}, 403),
    ("PUT", "/v1/catalog/products/absent/promotion", put_body(), WRITER, 404),
    ("DELETE", "/v1/catalog/products/absent/promotion", None, WRITER, 404),
    ("PUT", "/v1/catalog/products/PRD_2/promotion", put_body(), WRITER, 409),
    ("PUT", PROMOTION_PATH, put_body(percent=91), WRITER, 422),
    ("PUT", PROMOTION_PATH, put_body(percent=True), WRITER, 422),
    ("PUT", PROMOTION_PATH, put_body(percent="20"), WRITER, 422),
    ("PUT", PROMOTION_PATH, put_body(starts_at=NOW + HOUR), WRITER, 422),  # fin avant le début
    ("PUT", PROMOTION_PATH, {**put_body(), "starts_at": "2026-12-01T10:00:00"}, WRITER, 422),  # sans fuseau
])
def test_promotion_routes_refuse_with_the_documented_status(
    client: TestClient, repo: PromotionCatalog, method: str, path: str, body: Any, headers: dict[str, str], status: int,
) -> None:
    content = {"content": body, "headers": {"Content-Type": "application/json", **headers}} \
        if isinstance(body, str) else {"json": body, "headers": headers}

    response = client.request(method, path, **content)

    assert response.status_code == status, response.text
    assert isinstance(response.json()["detail"], (str, list))
    assert all(offer.promotion is None for offer in repo.offers.values())


# --- GraphQL ---------------------------------------------------------------------------------------------------

def test_graphql_price_is_discounted_and_exposes_the_list_price(client: TestClient, repo: PromotionCatalog) -> None:
    repo.offers["PRD_1"] = replace(repo.offers["PRD_1"], promotion=active(20))
    query = """{ product(id: "PRD_1") { price { amount currency listAmount discountPercent promotionEndsAt } } }"""

    price = client.post("/v1/catalog/graphql", json={"query": query}).json()["data"]["product"]["price"]

    assert price["amount"] == "10.00"
    assert (price["listAmount"], price["discountPercent"]) == ("12.50", 20)
    assert datetime.fromisoformat(price["promotionEndsAt"]) == NOW + HOUR

    repo.offers["PRD_1"] = replace(repo.offers["PRD_1"], promotion=None)
    price = client.post("/v1/catalog/graphql", json={"query": query}).json()["data"]["product"]["price"]
    assert price == {"amount": "12.50", "currency": "GBP", "listAmount": None, "discountPercent": None,
                     "promotionEndsAt": None}
