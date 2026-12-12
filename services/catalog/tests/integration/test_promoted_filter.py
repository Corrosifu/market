"""Filtre `promoted` de `GET /v1/catalog/products` contre un vrai MongoDB (ADR 0016)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pymongo.database import Database

NOW = datetime.now(UTC)
HOUR = timedelta(hours=1)
PRODUCTS = "/v1/catalog/products"


def seed(db: Database[dict[str, Any]], key: str, *, percent: int | None = None, start: timedelta = -HOUR,
         end: timedelta = HOUR, status: str = "active", category: str = "books", deleting: bool = False) -> None:
    product: dict[str, Any] = {"_id": key, "title": f"Produit {key}", "category": category, "seller_id": "s1",
                               "created_at": NOW, "status": status, "attributes": {}}
    if category == "books":
        product["attributes"] = {"author": "A", "isbn": "9782070409189"}
    if deleting:
        product["deletion_previous_status"] = "active"
    offer: dict[str, Any] = {"_id": f"offer-{key}", "product_id": key, "seller_id": "s1", "price_cents": 1000,
                             "currency": "GBP", "created_at": NOW}
    if percent is not None:
        offer["promotion"] = {"percent": percent, "starts_at": NOW + start, "ends_at": NOW + end}
    db.products.insert_one(product)
    db.offers.insert_one(offer)


@pytest.fixture
def db(mongo_db: Database[dict[str, Any]], api: TestClient) -> Database[dict[str, Any]]:
    mongo_db.sellers.insert_one({"_id": "s1", "name": "Boutique", "created_at": NOW})
    seed(mongo_db, "p-20", percent=20)
    seed(mongo_db, "p-50b", percent=50)
    seed(mongo_db, "p-50a", percent=50)
    seed(mongo_db, "p-plain")                                        # sans promotion
    seed(mongo_db, "p-expired", percent=90, start=-2 * HOUR, end=-HOUR)  # terminée
    seed(mongo_db, "p-future", percent=90, start=HOUR, end=2 * HOUR)     # pas commencée
    seed(mongo_db, "p-archived", percent=90, status="inactive")          # archivé
    seed(mongo_db, "p-deleting", percent=90, deleting=True)              # suppression en cours
    return mongo_db


def ids(response: Any) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def test_promoted_lists_only_active_promotions_by_percent_then_id(
    api: TestClient, db: Database[dict[str, Any]],
) -> None:
    response = api.get(PRODUCTS, params={"promoted": "true", "include_archived": "true"})  # sans effet : sans rôle
    assert response.status_code == 403
    response = api.get(PRODUCTS, params={"promoted": "true"})

    assert ids(response) == ["p-50a", "p-50b", "p-20"]
    prices = [item["price"] for item in response.json()["items"]]
    assert [(p["amount"], p["list_amount"], p["discount_percent"]) for p in prices] == [
        ("5.00", "10.00", 50), ("5.00", "10.00", 50), ("8.00", "10.00", 20),
    ]


def test_promoted_default_is_false_and_keeps_the_plain_listing(api: TestClient, db: Database[dict[str, Any]]) -> None:
    assert "p-plain" in ids(api.get(PRODUCTS, params={"first": 50}))
    assert "p-plain" in ids(api.get(PRODUCTS, params={"first": 50, "promoted": "false"}))


def test_promoted_uses_the_same_pagination_as_the_listing(api: TestClient, db: Database[dict[str, Any]]) -> None:
    assert ids(api.get(PRODUCTS, params={"promoted": "true", "first": 2})) == ["p-50a", "p-50b"]
    assert api.get(PRODUCTS, params={"promoted": "true", "first": 51}).status_code == 422
    assert api.get(PRODUCTS, params={"promoted": "true", "first": 0}).status_code == 422


def test_promoted_follows_a_promotion_set_through_the_api_and_its_expiry(
    api: TestClient, db: Database[dict[str, Any]],
) -> None:
    writer = {"X-User-Role": "catalog_manager", "X-User-Id": "manager"}
    body = {"percent": 90, "starts_at": (NOW - HOUR).isoformat(), "ends_at": (NOW + HOUR).isoformat()}
    assert api.put(f"{PRODUCTS}/p-plain/promotion", json=body, headers=writer).status_code == 200
    assert ids(api.get(PRODUCTS, params={"promoted": "true"}))[0] == "p-plain"

    assert api.delete(f"{PRODUCTS}/p-plain/promotion", headers=writer).status_code == 204
    assert "p-plain" not in ids(api.get(PRODUCTS, params={"promoted": "true"}))


def test_promoted_filters_by_category_and_refuses_free_text(api: TestClient, db: Database[dict[str, Any]]) -> None:
    assert ids(api.get(PRODUCTS, params={"promoted": "true", "category": "electronics"})) == []
    assert ids(api.get(PRODUCTS, params={"promoted": "true", "category": "books"})) == ["p-50a", "p-50b", "p-20"]
    assert api.get(PRODUCTS, params={"promoted": "true", "q": "Produit"}).status_code == 422


def test_promoted_is_empty_without_any_active_promotion(api: TestClient, mongo_db: Database[dict[str, Any]]) -> None:
    seed(mongo_db, "only-plain")
    assert ids(api.get(PRODUCTS, params={"promoted": "true"})) == []


def test_graphql_promoted_argument_matches_rest(api: TestClient, db: Database[dict[str, Any]]) -> None:
    query = "{ products(promoted: true, first: 2) { id price { amount listAmount discountPercent } } }"
    response = api.post("/v1/catalog/graphql", json={"query": query})
    assert response.status_code == 200, response.text
    products = response.json()["data"]["products"]
    assert [p["id"] for p in products] == ["p-50a", "p-50b"]
    assert products[0]["price"] == {"amount": "5.00", "listAmount": "10.00", "discountPercent": 50}


def test_offers_have_the_partial_promotion_index(api: TestClient, db: Database[dict[str, Any]]) -> None:
    index = db.offers.index_information()["promotion.ends_at_1"]
    assert index["partialFilterExpression"] == {"promotion": {"$exists": True}}
