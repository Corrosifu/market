"""Ordre de `GET /v1/catalog/products` : vitrine, puis produits avec image, puis `_id` (ADR 0016)."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient
from pymongo.database import Database

NOW = datetime.now(UTC)
PRODUCTS = "/v1/catalog/products"
IMAGE = [{"key": "img-1", "width": 320, "height": 240}]


def seed(db: Database[dict[str, Any]], key: str, *, showcase: bool | None = None, images: bool = False,
         status: str = "active") -> None:
    product: dict[str, Any] = {"_id": key, "title": f"Produit {key}", "category": "books", "seller_id": "s1",
                               "created_at": NOW, "status": status,
                               "attributes": {"author": "A", "isbn": "9782070409189"}}
    if showcase is not None:
        product["showcase"] = showcase
    if images:
        product["images"] = IMAGE
    db.products.insert_one(product)
    db.offers.insert_one({"_id": f"offer-{key}", "product_id": key, "seller_id": "s1", "price_cents": 1000,
                          "currency": "GBP", "created_at": NOW})


def ids(api: TestClient, **params: Any) -> list[str]:
    response = api.get(PRODUCTS, params={"first": 50, **params})
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def test_order_is_unchanged_without_showcase_nor_image(api: TestClient, mongo_db: Database[dict[str, Any]]) -> None:
    for key in ("c", "a", "b"):
        seed(mongo_db, key)
    assert ids(api) == ["a", "b", "c"]


def test_showcase_first_then_images_then_id(api: TestClient, mongo_db: Database[dict[str, Any]]) -> None:
    seed(mongo_db, "a-plain")
    seed(mongo_db, "b-photo", images=True)
    seed(mongo_db, "c-showcase-late", showcase=True)
    seed(mongo_db, "d-showcase-photo", showcase=True, images=True)
    seed(mongo_db, "e-photo", images=True)
    seed(mongo_db, "f-not-showcase", showcase=False)
    seed(mongo_db, "g-archived-showcase", showcase=True, status="inactive")

    assert ids(api) == ["c-showcase-late", "d-showcase-photo", "b-photo", "e-photo", "a-plain", "f-not-showcase"]


def test_pagination_applies_after_the_showcase_order(api: TestClient, mongo_db: Database[dict[str, Any]]) -> None:
    seed(mongo_db, "a-plain")
    seed(mongo_db, "b-showcase", showcase=True)
    seed(mongo_db, "c-photo", images=True)

    assert ids(api, first=1) == ["b-showcase"]
    assert ids(api, first=2) == ["b-showcase", "c-photo"]
    assert ids(api, category="books", first=3) == ["b-showcase", "c-photo", "a-plain"]


def test_showcase_is_not_a_public_field_and_text_search_still_works(
    api: TestClient, mongo_db: Database[dict[str, Any]],
) -> None:
    seed(mongo_db, "a-plain")
    seed(mongo_db, "b-showcase", showcase=True)
    item = api.get(f"{PRODUCTS}/b-showcase").json()
    assert "showcase" not in item
    assert ids(api, q="Produit") == ["b-showcase", "a-plain"]


def test_graphql_products_follow_the_same_order(api: TestClient, mongo_db: Database[dict[str, Any]]) -> None:
    seed(mongo_db, "a-plain")
    seed(mongo_db, "b-showcase", showcase=True)
    response = api.post("/v1/catalog/graphql", json={"query": "{ products(first: 2) { id } }"})
    assert [p["id"] for p in response.json()["data"]["products"]] == ["b-showcase", "a-plain"]


def test_validator_accepts_a_boolean_showcase_only(mongo_db: Database[dict[str, Any]], api: TestClient) -> None:
    import pytest
    from pymongo.errors import WriteError

    seed(mongo_db, "a", showcase=True)
    with pytest.raises(WriteError):
        mongo_db.products.update_one({"_id": "a"}, {"$set": {"showcase": "oui"}})
