"""Promotion contre un vrai MongoDB : écriture sur l'offre affichée, validateur de la collection `offers`."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pymongo.database import Database
from pymongo.errors import WriteError

NOW = datetime.now(UTC)
HOUR = timedelta(hours=1)
WRITER = {"X-User-Role": "catalog_manager", "X-User-Id": "manager"}
BODY = {"percent": 20, "starts_at": (NOW - HOUR).isoformat(), "ends_at": (NOW + HOUR).isoformat()}


@pytest.fixture
def db(mongo_db: Database[dict[str, Any]], api: TestClient) -> Database[dict[str, Any]]:
    """Un produit à deux offres GBP : la remise doit suivre l'offre que le catalogue affiche (plus petit `_id`)."""
    mongo_db.sellers.insert_one({"_id": "s1", "name": "Boutique", "created_at": NOW})
    mongo_db.products.insert_one({"_id": "p1", "title": "Roman", "category": "books", "seller_id": "s1",
                                  "created_at": NOW, "attributes": {"author": "A", "isbn": "9782070409189"}})
    mongo_db.offers.insert_many([
        {"_id": "offer-b", "product_id": "p1", "seller_id": "s1", "price_cents": 900, "currency": "GBP",
         "created_at": NOW},
        {"_id": "offer-a", "product_id": "p1", "seller_id": "s1", "price_cents": 1250, "currency": "GBP",
         "created_at": NOW},
    ])
    return mongo_db


def test_promotion_is_stored_on_the_displayed_offer_and_removed_by_delete(
    api: TestClient, db: Database[dict[str, Any]],
) -> None:
    assert api.put("/v1/catalog/products/p1/promotion", json=BODY, headers=WRITER).status_code == 200

    stored = db.offers.find_one({"_id": "offer-a"})
    assert stored is not None and stored["promotion"]["percent"] == 20
    other = db.offers.find_one({"_id": "offer-b"})
    assert other is not None and "promotion" not in other
    price = api.get("/v1/catalog/products/p1").json()["price"]
    assert (price["amount"], price["list_amount"], price["discount_percent"]) == ("10.00", "12.50", 20)

    assert api.delete("/v1/catalog/products/p1/promotion", headers=WRITER).status_code == 204
    stored = db.offers.find_one({"_id": "offer-a"})
    assert stored is not None and "promotion" not in stored


@pytest.mark.parametrize("promotion", [
    {"percent": 91, "starts_at": NOW, "ends_at": NOW + HOUR},
    {"percent": 20, "starts_at": NOW, "ends_at": NOW + HOUR, "code": "PROMO"},
    {"percent": 20, "starts_at": NOW},
])
def test_offers_validator_refuses_a_malformed_promotion(
    db: Database[dict[str, Any]], promotion: dict[str, Any],
) -> None:
    with pytest.raises(WriteError):
        db.offers.update_one({"_id": "offer-a"}, {"$set": {"promotion": promotion}})
