"""API REST du catalogue contre MongoDB : lecture bornée, création réservée au vendeur, entrées hostiles sans effet."""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from market_catalog.adapters import inventory
from market_catalog.adapters.mongo import MongoCatalog, open_catalog
from market_catalog.adapters.schemas import load_category_schemas
from market_catalog.api.rest import ProductIn
from market_catalog.application.products import create_product
from market_catalog.domain.model import Product, Seller
from market_catalog.settings import MAX_PAGE_SIZE, SCHEMAS_DIR
from market_common.roles import Role
from pymongo import monitoring
from pymongo.database import Database

SELLER_ID = "0b8a3c1e-8f5e-5a7e-9a4e-3f6c2d1b0a99"
NOW = datetime(2026, 11, 15, tzinfo=UTC)
BOOK = {"title": "Les Misérables", "category": "books", "price_gbp": "12.50", "initial_stock": 5,
        "attributes": {"author": "Hugo", "isbn": "9782070409189"}}
SELLER_HEADERS = {"X-User-Role": Role.SELLER, "X-User-Id": SELLER_ID}
SERVICE_HEADERS = {"X-User-Role": Role.SERVICE_ACCOUNT, "X-User-Id": "dashboard"}
NO_PROMOTION = {"list_amount": None, "discount_percent": None, "promotion_ends_at": None}


@pytest.fixture
def db(mongo_db: Database[dict[str, Any]], api: TestClient) -> Database[dict[str, Any]]:
    """Base préparée après le démarrage de l'application (collections et validateurs en place)."""
    mongo_db.sellers.insert_one({"_id": SELLER_ID, "name": "Boutique", "created_at": NOW})
    mongo_db.products.insert_many([
        {"_id": f"p-{i:02d}", "title": f"Produit {i}", "category": "books" if i % 2 else "electronics",
         "seller_id": SELLER_ID, "created_at": NOW,
         "attributes": {"author": "A", "isbn": "9782070409189"} if i % 2 else {"brand": "B", "warranty_months": 12}}
        for i in range(MAX_PAGE_SIZE + 5)
    ])
    return mongo_db


def test_products_are_listed_and_filtered_by_category(api: TestClient, db: Database[dict[str, Any]]) -> None:
    response = api.get("/v1/catalog/products", params={"category": "books", "first": 3})

    assert response.status_code == 200
    items = response.json()["items"]
    assert [p["id"] for p in items] == ["p-01", "p-03", "p-05"]
    assert {(p["category"], p["seller_id"]) for p in items} == {("books", SELLER_ID)}
    assert items[0]["title"] == "Produit 1"


def test_photos_are_exposed_in_rest_and_graphql_and_survive_patch(
    api: TestClient, db: Database[dict[str, Any]],
) -> None:
    stored: list[dict[str, Any]] = [
        {"key": "cover-2", "width": 20, "height": 30}, {"key": "cover_1", "width": 30, "height": 20},
    ]
    db.products.update_one({"_id": "p-01"}, {"$set": {"images": stored}})
    expected = [{"url": "/images/" + photo["key"] + ".webp", "width": photo["width"], "height": photo["height"]}
                for photo in stored]
    path = "/v1/catalog/products/p-01"
    assert api.get(path).json()["images"] == expected
    assert api.get("/v1/catalog/products/p-03").json()["images"] == []
    gql = api.post("/v1/catalog/graphql", json={"query": '{ product(id: "p-01") { images { url width height } } }'})
    assert gql.json() == {"data": {"product": {"images": expected}}}

    updated = api.patch(path, json={"title": "Titre modifié"}, headers=SELLER_HEADERS)
    assert updated.status_code == 200
    assert updated.json()["images"] == expected
    assert db.products.find_one({"_id": "p-01"}, {"images": 1, "_id": 0}) == {"images": stored}


def test_text_search_matches_title_and_description_with_category_and_visibility_filters(
    api: TestClient, db: Database[dict[str, Any]],
) -> None:
    db.products.update_one({"_id": "p-01"}, {"$set": {"title": "Guide de Saturne"}})
    db.products.update_one({"_id": "p-03"}, {"$set": {"description": "Observer Saturne"}})
    db.products.update_one({"_id": "p-05"}, {"$set": {"title": "Saturne", "status": "inactive"}})
    db.products.update_one({"_id": "p-02"}, {"$set": {"title": "Saturne"}})

    response = api.get("/v1/catalog/products", params={"q": "saturne", "category": "books"})

    assert response.status_code == 200, response.text
    assert [product["id"] for product in response.json()["items"]] == ["p-01", "p-03"]


def test_text_search_lists_titles_containing_the_query_first(api: TestClient, db: Database[dict[str, Any]]) -> None:
    db.products.update_one({"_id": "p-01"}, {"$set": {"title": "Accessoire", "description": "Compatible Saturne"}})
    db.products.update_one({"_id": "p-03"}, {"$set": {"title": "Guide de Saturne"}})

    response = api.get("/v1/catalog/products", params={"q": "saturne", "category": "books"})

    assert response.status_code == 200, response.text
    ids = [product["id"] for product in response.json()["items"]]
    assert ids.index("p-03") < ids.index("p-01")


def test_text_search_bounds_request_and_database_work(app_factory: Callable[..., TestClient]) -> None:
    finds: list[dict[str, Any]] = []

    class ProductFinds(monitoring.CommandListener):
        def started(self, event: monitoring.CommandStartedEvent) -> None:
            if event.command_name == "aggregate" and event.command["aggregate"] == "products":
                # La liste est une agrégation : `$match` en tête porte le filtre, `maxTimeMS` borne la recherche.
                finds.append({**event.command, "filter": event.command["pipeline"][0]["$match"]})

        def succeeded(self, event: monitoring.CommandSucceededEvent) -> None:
            pass

        def failed(self, event: monitoring.CommandFailedEvent) -> None:
            pass

    path = "/v1/catalog/products"
    with app_factory(event_listeners=[ProductFinds()]) as client:
        for q in ("x" * 101, ",".join(f"terme{i}" for i in range(11))):
            assert client.get(path, params={"q": q}).status_code == 422
        assert finds == []

        for q in ("", "  "):
            assert client.get(path, params={"q": q}).status_code == 200
            assert "$text" not in finds[-1]["filter"]

        assert client.get(path, params={"q": "saturne"}).status_code == 200
        assert finds[-1]["filter"]["$text"] == {"$search": "saturne"}
        assert finds[-1]["maxTimeMS"] == 500


def test_public_categories_are_the_categories_loaded_at_startup(api: TestClient) -> None:
    response = api.get("/v1/catalog/categories")

    assert response.status_code == 200
    assert response.json() == {"items": sorted(load_category_schemas(SCHEMAS_DIR))}


def test_public_category_metadata_preserves_types_and_validation_rules(api: TestClient) -> None:
    electronics = api.get("/v1/catalog/categories/electronics/schema")
    books = api.get("/v1/catalog/categories/books/schema")

    assert electronics.status_code == books.status_code == 200
    assert electronics.json()["category"] == "electronics"
    attributes = electronics.json()["attributes"]
    assert attributes["warranty_months"] == {
        "type": ["int", "long"], "minimum": 0, "maximum": 120, "required": True,
    }
    assert attributes["connectivity"] == {
        "type": "string", "enum": ["bluetooth", "wifi", "usb", "wired"], "required": False,
    }
    isbn = books.json()["attributes"]["isbn"]
    assert isbn == {"type": "string", "pattern": "^(97[89][0-9]{10}|[0-9]{9}[0-9X])$", "required": False}


def test_unknown_category_schema_returns_404(api: TestClient) -> None:
    response = api.get("/v1/catalog/categories/unknown/schema")
    assert response.status_code == 404
    assert response.json() == {"detail": "catégorie inconnue"}


def test_batch_prices_return_only_gbp_offers_with_product_titles_including_archived_products(
    api: TestClient, db: Database[dict[str, Any]],
) -> None:
    gbp_sku, eur_sku = "SKU-000000000001", "SKU-000000000002"
    for product_id, sku in (("p-01", gbp_sku), ("p-03", eur_sku)):
        db.products.update_one({"_id": product_id}, {"$set": {"sku": sku}})
    db.products.update_one({"_id": "p-01"}, {"$set": {"status": "inactive"}})
    for product_id, currency in (("p-01", "EUR"), ("p-01", "GBP"), ("p-03", "EUR")):
        db.offers.insert_one({"_id": f"{currency}-{product_id}", "product_id": product_id,
                              "seller_id": SELLER_ID, "price_cents": 1250, "currency": currency, "created_at": NOW})
    db.offers.insert_one({"_id": "OFFER_SYN_1", "product_id": "p-05", "seller_id": SELLER_ID,
                          "price_cents": 1920, "currency": "GBP", "created_at": NOW})

    response = api.get("/v1/catalog/prices", headers=SERVICE_HEADERS,
                       params={"skus": f"{eur_sku}, {gbp_sku},OFFER_SYN_1,EUR-p-03,unknown,{gbp_sku}"})

    assert response.status_code == 200, response.text
    assert response.json() == {"items": [
        {"sku": gbp_sku, "title": "Produit 1", "amount": "12.50", "currency": "GBP", **NO_PROMOTION},
        {"sku": "OFFER_SYN_1", "title": "Produit 5", "amount": "19.20", "currency": "GBP", **NO_PROMOTION},
    ]}


def test_batch_prices_enforce_count_and_length_limits(api: TestClient) -> None:
    skus = [f"SKU-{index:012X}" for index in range(MAX_PAGE_SIZE + 1)]
    path = "/v1/catalog/prices"

    assert api.get(path, headers=SERVICE_HEADERS, params={"skus": ",".join(skus[:-1])}).json() == {"items": []}
    for invalid in (",".join(skus), "A" * 65, " " * 3250 + "SKU-1"):
        assert api.get(path, headers=SERVICE_HEADERS, params={"skus": invalid}).status_code == 422


def test_patch_replaces_category_attributes_and_sets_gbp_price(
    api: TestClient, db: Database[dict[str, Any]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = "/v1/catalog/products/p-01"
    db.products.update_one({"_id": "p-01"}, {"$set": {"description": "À retirer", "provenance_kind": "dataset"}})
    stock = AsyncMock(return_value=None)
    monkeypatch.setattr(inventory.InventoryClient, "stock_by_sku", stock)

    response = api.patch(path, headers=SELLER_HEADERS, json={
        "title": "Radio", "category": "electronics", "attributes": {"brand": "Acme", "warranty_months": 24},
        "description": None, "price_gbp": "19.90",
    })

    assert response.status_code == 200, response.text
    assert response.json() == api.get(path).json()
    offer = db.offers.find_one({"product_id": "p-01"}, {"_id": 1})
    assert offer is not None
    assert response.json() == {
        "id": "p-01", "title": "Radio", "category": "electronics",
        "attributes": {"brand": "Acme", "warranty_months": 24}, "description": None,
        "price": {"amount": "19.90", "currency": "GBP", **NO_PROMOTION}, "seller_id": SELLER_ID,
        "sku": offer["_id"],
        "status": "active", "in_stock": None, "availability": None, "images": [],
    }
    assert db.products.find_one({"_id": "p-01", "provenance_kind": "dataset"}) is not None


def test_patch_revalidates_existing_attributes_and_leaves_price_unchanged_on_rejection(
    api: TestClient, db: Database[dict[str, Any]],
) -> None:
    path = "/v1/catalog/products/p-01"

    response = api.patch(path, headers=SELLER_HEADERS, json={"category": "electronics", "price_gbp": "19.90"})

    assert response.status_code == 422, response.text
    assert api.get(path).json()["category"] == "books"
    assert db.offers.count_documents({"product_id": "p-01"}) == 0


@pytest.mark.parametrize("patch", [{"title": "Nouveau titre"}, {"price_gbp": "19.90"}])
def test_patch_cannot_write_after_deletion_starts(
    api: TestClient, db: Database[dict[str, Any]], monkeypatch: pytest.MonkeyPatch, patch: dict[str, str],
) -> None:
    repo: MongoCatalog = api.app.state.catalog
    find = repo.find_product

    async def find_then_mark_for_deletion(product_id: str, *, include_archived: bool) -> Product | None:
        product = await find(product_id, include_archived=include_archived)
        await repo.begin_product_deletion(product_id)
        return product

    monkeypatch.setattr(repo, "find_product", find_then_mark_for_deletion)

    response = api.patch("/v1/catalog/products/p-01", headers=SELLER_HEADERS, json=patch)

    assert response.status_code == 404, response.text
    assert db.products.find_one({"_id": "p-01", "title": "Produit 1", "deletion_previous_status": "active"})
    assert db.offers.count_documents({"product_id": "p-01"}) == 0


@pytest.mark.parametrize("first", [0, -1, MAX_PAGE_SIZE + 1, 1_000_000])
def test_first_outside_the_bound_is_refused(api: TestClient, db: Database[dict[str, Any]], first: int) -> None:
    response = api.get("/v1/catalog/products", params={"first": first})

    assert response.status_code == 422


def test_first_at_the_bound_returns_at_most_the_bound(api: TestClient, db: Database[dict[str, Any]]) -> None:
    response = api.get("/v1/catalog/products", params={"first": MAX_PAGE_SIZE})

    assert response.status_code == 200
    assert len(response.json()["items"]) == MAX_PAGE_SIZE


@pytest.mark.parametrize("category", ['{"$ne": null}', "$where", "books' || '1'=='1"])
def test_operator_shaped_category_filter_has_no_effect(
    api: TestClient, db: Database[dict[str, Any]], category: str
) -> None:
    response = api.get("/v1/catalog/products", params={"category": category})

    assert response.status_code == 422
    assert "items" not in response.json()


@pytest.fixture
def stock_http(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> Mock:
    connection = Mock()
    monkeypatch.setattr(inventory, "HTTPConnection", Mock(return_value=connection))
    api.app.state.inventory = inventory.InventoryClient("http://inventory:8000")
    return connection


def stock_response(status: int, body: bytes = b"") -> MagicMock:
    response = MagicMock(status=status)
    response.__enter__.return_value = response
    response.read.return_value = body
    return response


def test_restore_product_without_sku_skips_inventory(
    api: TestClient, db: Database[dict[str, Any]], stock_http: Mock,
) -> None:
    db.products.update_one({"_id": "p-01"}, {"$set": {"status": "inactive"}})

    response = api.post("/v1/catalog/products/p-01/restore", headers=SELLER_HEADERS)

    assert response.status_code == 200, response.text
    assert response.json() == {"id": "p-01", "status": "active"}
    assert db.products.find_one({"_id": "p-01", "sku": {"$exists": False}, "status": "active"})
    stock_http.request.assert_not_called()


def test_archive_hides_product_and_restore_accepts_an_existing_stock_row_at_zero(
    api: TestClient, db: Database[dict[str, Any]], stock_http: Mock,
) -> None:
    path = "/v1/catalog/products/p-01"
    sku = "SKU-000000000001"
    db.products.update_one({"_id": "p-01"}, {"$set": {"sku": sku}})
    stock_http.getresponse.return_value = stock_response(200, b'{"items":[]}')

    assert api.post(path + "/archive", headers=SELLER_HEADERS).json() == {"id": "p-01", "status": "inactive"}
    assert api.get(path).status_code == 404
    assert api.get(path, headers=SELLER_HEADERS).json()["status"] == "inactive"
    assert api.post(path + "/restore", headers=SELLER_HEADERS).status_code == 409
    assert api.get(path).status_code == 404

    stock_http.getresponse.return_value = stock_response(200, json.dumps({
        "items": [{"sku": sku, "available": 0}],
    }).encode())
    assert api.post(path + "/restore", headers=SELLER_HEADERS).json() == {"id": "p-01", "status": "active"}
    assert api.get(path).json()["in_stock"] is False


def test_restore_returns_404_if_product_is_deleted_during_stock_lookup(
    api: TestClient, db: Database[dict[str, Any]], stock_http: Mock,
) -> None:
    sku = "SKU-000000000001"
    db.products.update_one({"_id": "p-01"}, {"$set": {"sku": sku, "status": "inactive"}})

    def stock_reply_after_product_deletion() -> MagicMock:
        db.products.delete_one({"_id": "p-01"})
        return stock_response(200, json.dumps({"items": [{"sku": sku, "available": 0}]}).encode())

    stock_http.getresponse.side_effect = stock_reply_after_product_deletion

    response = api.post("/v1/catalog/products/p-01/restore", headers=SELLER_HEADERS)

    assert response.status_code == 404, response.text
    assert db.products.find_one({"_id": "p-01"}) is None


@pytest.mark.parametrize("previous_status", ["active", "inactive"])
def test_delete_of_reserved_sku_restores_previous_visibility(
    api: TestClient, db: Database[dict[str, Any]], stock_http: Mock, previous_status: str,
) -> None:
    path = "/v1/catalog/products/p-01"
    sku = "SKU-000000000001"
    db.products.update_one({"_id": "p-01"}, {"$set": {"sku": sku, "status": previous_status}})
    db.offers.insert_one({"_id": "offer-1", "product_id": "p-01", "seller_id": SELLER_ID,
                          "price_cents": 1250, "currency": "GBP", "created_at": NOW})

    def check_hidden_first() -> MagicMock:
        assert db.products.find_one({"_id": "p-01", "status": "inactive"}) is not None
        assert db.offers.count_documents({"product_id": "p-01"}) == 1
        return stock_response(409)

    stock_http.getresponse.side_effect = check_hidden_first
    response = api.delete(path, headers=SELLER_HEADERS)

    assert response.status_code == 409
    assert "archivez-le plutôt" in response.json()["detail"]
    assert stock_http.request.call_args.args == ("DELETE", f"/v1/inventory/{sku}")
    assert db.products.find_one({"_id": "p-01", "status": previous_status}) is not None
    assert db.offers.count_documents({"product_id": "p-01"}) == 1


def test_delete_removes_product_and_all_its_offers(
    api: TestClient, db: Database[dict[str, Any]], stock_http: Mock,
) -> None:
    path = "/v1/catalog/products/p-01"
    db.products.update_one({"_id": "p-01"}, {"$set": {"sku": "SKU-000000000001"}})
    db.offers.insert_many([
        {"_id": currency, "product_id": "p-01", "seller_id": SELLER_ID,
         "price_cents": 1250, "currency": currency, "created_at": NOW}
        for currency in ("GBP", "EUR")
    ])
    stock_http.getresponse.return_value = stock_response(204)

    response = api.delete(path, headers=SELLER_HEADERS)

    assert response.status_code == 204 and response.content == b""
    assert api.get(path, headers=SELLER_HEADERS).status_code == 404
    assert db.offers.count_documents({"product_id": "p-01"}) == 0


def test_uncertain_deletion_remains_hidden_and_can_resume_after_restart(
    api: TestClient, db: Database[dict[str, Any]], stock_http: Mock, app_factory: Callable[..., TestClient],
) -> None:
    path = "/v1/catalog/products/p-01"
    db.products.update_one({"_id": "p-01"}, {"$set": {"sku": "SKU-000000000001"}})
    stock_http.getresponse.return_value = stock_response(503)

    assert api.delete(path, headers=SELLER_HEADERS).status_code == 503

    with app_factory() as restarted:
        restarted.app.state.inventory = inventory.InventoryClient("http://inventory:8000")
        stock_http.getresponse.return_value = stock_response(
            200, b'{"items":[{"sku":"SKU-000000000001","available":2}]}',
        )
        assert restarted.get(path).status_code == 404
        assert restarted.post(path + "/restore", headers=SELLER_HEADERS).status_code == 409
        stock_http.getresponse.return_value = stock_response(404)
        assert restarted.delete(path, headers=SELLER_HEADERS).status_code == 204
        assert restarted.get(path, headers=SELLER_HEADERS).status_code == 404


def test_seller_creates_a_product_that_is_then_listed(
    api: TestClient, db: Database[dict[str, Any]], stock_http: Mock,
) -> None:
    stock_http.getresponse.return_value = stock_response(200)

    response = api.post("/v1/catalog/products", json=BOOK, headers=SELLER_HEADERS)

    assert response.status_code == 201, response.text
    created = response.json()
    assert (created["title"], created["category"], created["seller_id"]) == (BOOK["title"], "books", SELLER_ID)
    stored = db.products.find_one({"_id": created["id"]})
    assert stored is not None and stored["attributes"] == BOOK["attributes"]
    assert stored["status"] == "active"
    assert created["status"] == "active" and created["in_stock"] is True
    assert created["price"] == {"amount": "12.50", "currency": "GBP", **NO_PROMOTION}
    offer = db.offers.find_one({"product_id": created["id"]})
    assert offer is not None
    assert (offer["price_cents"], offer["seller_id"], offer["currency"]) == (1250, SELLER_ID, "GBP")
    (method, path), kwargs = stock_http.request.call_args
    assert (method, path) == ("PUT", f"/v1/inventory/{created['sku']}")
    assert kwargs["headers"]["X-User-Id"] == "catalog"
    assert kwargs["headers"]["X-User-Role"] == Role.SERVICE_ACCOUNT
    assert json.loads(kwargs["body"]) == {"available": 5, "seller_id": SELLER_ID}


@pytest.mark.parametrize(("stock_status", "put_attempts"), [(409, 1), (503, 3)])
def test_failed_stock_returns_503_and_cleans_mongo_even_if_stock_is_missing(
    api: TestClient, db: Database[dict[str, Any]], stock_http: Mock, caplog: pytest.LogCaptureFixture,
    stock_status: int, put_attempts: int,
) -> None:
    stock_http.getresponse.side_effect = [stock_response(stock_status)] * put_attempts + [stock_response(404)]
    before = db.products.count_documents({})

    response = api.post("/v1/catalog/products", json=BOOK, headers=SELLER_HEADERS)

    assert response.status_code == 503, response.text
    *puts, delete = stock_http.request.call_args_list
    assert len(puts) == put_attempts
    method, path = puts[0].args
    assert method == "PUT" and all(put.args == (method, path) for put in puts)
    assert delete.args == ("DELETE", path)
    assert "impossible de retirer le stock" not in caplog.text
    assert db.products.count_documents({}) == before
    assert db.offers.count_documents({}) == 0


@pytest.mark.parametrize(("headers", "expected"), [
    ({}, 401),
    ({"X-User-Role": Role.CLIENT, "X-User-Id": SELLER_ID}, 403),
    ({"X-User-Role": Role.OPS, "X-User-Id": SELLER_ID}, 403),
    ({"X-User-Role": "", "X-User-Id": SELLER_ID}, 401),
])
def test_creation_is_refused_outside_the_seller_role(
    api: TestClient, db: Database[dict[str, Any]], headers: dict[str, str], expected: int
) -> None:
    before = db.products.count_documents({})

    response = api.post("/v1/catalog/products", json=BOOK, headers=headers)

    assert response.status_code == expected
    assert db.products.count_documents({}) == before


@pytest.mark.parametrize("body", [
    {"title": "", "category": "unknown_category", "attributes": {"$where": "1"}},
    {"category": {"$ne": None}},
    {},
])
def test_role_is_checked_before_the_body_is_validated(
    api: TestClient, db: Database[dict[str, Any]], body: dict[str, Any]
) -> None:
    before = db.products.count_documents({})

    response = api.post("/v1/catalog/products", json=body, headers={"X-User-Role": "client", "X-User-Id": SELLER_ID})

    assert response.status_code == 403, response.text
    assert db.products.count_documents({}) == before


def test_seller_without_seller_record_is_refused(api: TestClient, db: Database[dict[str, Any]]) -> None:
    response = api.post("/v1/catalog/products", json=BOOK, headers={"X-User-Role": "seller", "X-User-Id": "nobody"})

    assert response.status_code == 403


@pytest.mark.parametrize("body", [
    {**BOOK, "attributes": {"brand": "Acme", "warranty_months": 12}},       # attributs d'une autre catégorie
    {**BOOK, "attributes": {"author": "Hugo", "isbn": "123"}},              # isbn invalide
    {**BOOK, "category": "unknown_category"},                                            # catégorie sans schéma
    {**BOOK, "category": {"$ne": None}},                                     # opérateur à la place d'une chaîne
    {**BOOK, "attributes": {"author": {"$gt": ""}, "isbn": "9782070409189"}},
    {**BOOK, "seller_id": "someone-else"},                                   # champ non prévu
    {**BOOK, "title": ""},
])
def test_invalid_product_is_refused_and_not_stored(
    api: TestClient, db: Database[dict[str, Any]], body: dict[str, Any]
) -> None:
    before = db.products.count_documents({})

    response = api.post("/v1/catalog/products", json=body, headers=SELLER_HEADERS)

    assert response.status_code == 422, response.text
    assert db.products.count_documents({}) == before



def test_catalog_reads_batched_stock_and_offer_price_for_list_and_detail(
    api: TestClient, db: Database[dict[str, Any]], stock_http: Mock,
) -> None:
    skus = ["SKU-000000000001", "SKU-000000000002"]
    for product_id, sku in zip(("p-01", "p-03"), skus, strict=True):
        db.products.update_one({"_id": product_id}, {"$set": {"sku": sku, "status": "active"}})
    db.offers.insert_many([
        {"_id": "offer-1", "product_id": "p-01", "seller_id": SELLER_ID, "price_cents": 1250,
         "currency": "GBP", "created_at": NOW},
        {"_id": "offer-2", "product_id": "p-03", "seller_id": SELLER_ID, "price_cents": 1000,
         "currency": "EUR", "created_at": NOW},
    ])
    stock_http.getresponse.return_value = stock_response(200, json.dumps({"items": [
        {"sku": skus[0], "available": 6}, {"sku": skus[1], "available": 0},
    ]}).encode())

    response = api.get("/v1/catalog/products", params={"category": "books", "first": 3})

    assert response.status_code == 200, response.text
    first, second, legacy = response.json()["items"]
    assert (first["id"], first["status"], first["in_stock"]) == ("p-01", "active", True)
    assert first["availability"] == "available" and "available" not in first
    assert first["price"] == {"amount": "12.50", "currency": "GBP", **NO_PROMOTION}
    assert second["in_stock"] is False and second["price"] is None
    assert second["availability"] == "out_of_stock"
    assert legacy["status"] == "active" and legacy["sku"] is legacy["price"] is legacy["in_stock"] is None
    assert legacy["availability"] is None
    [(args, kwargs)] = stock_http.request.call_args_list
    method, path = args
    assert method == "GET" and urlsplit(path).path == "/v1/inventory"
    assert parse_qs(urlsplit(path).query)["skus"] == [",".join(skus)]
    assert kwargs["headers"] == {"X-User-Id": "catalog", "X-User-Role": Role.SERVICE_ACCOUNT}

    assert api.get("/v1/catalog/products/p-01").json() == first


def test_outage_returns_product_detail_with_unknown_stock(
    api: TestClient, db: Database[dict[str, Any]], stock_http: Mock,
) -> None:
    db.products.update_one({"_id": "p-01"}, {"$set": {"sku": "SKU-000000000001"}})
    stock_http.getresponse.return_value = stock_response(503)

    response = api.get("/v1/catalog/products/p-01")

    assert response.status_code == 200, response.text
    assert response.json()["in_stock"] is None
    assert response.json()["availability"] is None
    assert [args[0] for args, _ in stock_http.request.call_args_list] == ["GET"] * 3


@pytest.mark.anyio
async def test_interrupted_creation_stays_invisible_after_restart(
    app_factory: Callable[..., TestClient], mongo_url: str, mongo_db: Database[dict[str, Any]],
) -> None:
    class ProcessInterrupted(BaseException):
        """Simule l'arrêt du processus avant que l'appel de stock ne parte."""

    stock = Mock(spec=inventory.InventoryClient)
    stock.put_stock.side_effect = ProcessInterrupted
    async with open_catalog(mongo_url) as (repo, categories):
        await repo.upsert_seller(Seller(id=SELLER_ID, name="Boutique"), NOW)
        with pytest.raises(ProcessInterrupted):
            await create_product(
                repo, stock, ProductIn.model_validate(BOOK).to_draft(), role=Role.SELLER,
                user_id=SELLER_ID, categories=frozenset(categories), now=NOW, low_stock_threshold=5,
            )
    [stored] = list(mongo_db.products.find())
    product_id = stored["_id"]
    assert stored["status"] == "inactive"
    assert mongo_db.offers.count_documents({"product_id": product_id}) == 1
    stock.delete_stock.assert_not_awaited()

    with app_factory() as restarted:
        products = "/v1/catalog/products"
        detail = products + f"/{product_id}"
        archived = {"include_archived": "true"}
        customer = {"X-User-Role": Role.CUSTOMER, "X-User-Id": "reader"}
        assert restarted.get(products).json() == {"items": []}
        assert restarted.get(detail).status_code == 404
        assert restarted.get(detail, headers=customer).status_code == 404
        assert restarted.get(products, params=archived, headers=customer).status_code == 403
        assert restarted.get(products, params=archived).status_code == 403

        restarted.app.state.inventory.stock_by_sku = AsyncMock(return_value={})
        headers = {"X-User-Role": Role.ADMIN, "X-User-Id": "admin-test"}
        response = restarted.get(products, headers=headers, params=archived)
        assert response.status_code == 200, response.text
        [pending] = response.json()["items"]
        assert pending["id"] == product_id and pending["status"] == "inactive" and pending["in_stock"] is False
        assert restarted.get(detail, headers=headers).json() == pending

        graphql = restarted.post("/v1/catalog/graphql", json={
            "query": "query($id: ID!) { products { id } product(id: $id) { id } }",
            "variables": {"id": product_id},
        })
        assert graphql.json() == {"data": {"products": [], "product": None}}
