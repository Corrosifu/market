"""Entrées hostiles sur `POST /v1/catalog/products` : refus 4xx, jamais 500, rien d'enregistré.

L'application n'est pas démarrée : un dépôt en mémoire est posé sur `app.state` à la place de MongoDB.
"""
from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from market_catalog.main import create_app
from market_catalog.settings import MAX_ATTRIBUTE_DEPTH, CatalogSettings
from market_common.roles import Role
from pydantic import SecretStr

from services.catalog.tests.unit.test_products_use_cases import SELLER, InMemoryCatalog, InventoryStub

HEADERS = {"X-User-Role": Role.SELLER, "X-User-Id": SELLER.id}


@pytest.fixture
def repo() -> InMemoryCatalog:
    return InMemoryCatalog()


@pytest.fixture
def client(repo: InMemoryCatalog) -> TestClient:
    app = create_app(CatalogSettings(mongo_url=SecretStr("mongodb://unused.invalid/catalog"), environment="test"))
    app.state.catalog = repo
    app.state.inventory = InventoryStub(repo)
    app.state.category_schemas = {"books": {}, "electronics": {}}
    return TestClient(app, raise_server_exceptions=False)


def book(attributes: dict[str, Any]) -> dict[str, Any]:
    return {"title": "Livre", "category": "books", "price_gbp": "10.00", "initial_stock": 0,
            "attributes": {"author": "A", "isbn": "9782070409189", **attributes}}


def nested(depth: int) -> Any:
    value: Any = 1
    for _ in range(depth):
        value = {"k": value}
    return value


def test_attributes_at_the_depth_limit_are_accepted(client: TestClient, repo: InMemoryCatalog) -> None:
    # `attributes` compte pour un niveau : sa valeur la plus imbriquée est à MAX_ATTRIBUTE_DEPTH.
    response = client.post("/v1/catalog/products", json=book({"n": nested(MAX_ATTRIBUTE_DEPTH - 1)}), headers=HEADERS)

    assert response.status_code == 201, response.text
    assert len(repo.products) == 1


@pytest.mark.parametrize("attributes", [
    {"n": nested(MAX_ATTRIBUTE_DEPTH)},
    {"n": [[[[[[[[1]]]]]]]]},
    {"n": 2**63},
    {"n": -(2**63) - 1},
    {"n": [1, {"m": 10**30}]},
    {"n": {"$gt": ""}},
])
def test_hostile_attributes_are_refused_with_422(
    client: TestClient, repo: InMemoryCatalog, attributes: dict[str, Any]
) -> None:
    response = client.post("/v1/catalog/products", json=book(attributes), headers=HEADERS)

    assert response.status_code == 422, response.text
    assert repo.products == []


def test_64_bit_integer_bounds_are_accepted(client: TestClient, repo: InMemoryCatalog) -> None:
    response = client.post("/v1/catalog/products", json=book({"n": 2**63 - 1, "m": -(2**63)}), headers=HEADERS)

    assert response.status_code == 201, response.text


def test_extremely_deep_json_body_is_refused_without_server_error(client: TestClient, repo: InMemoryCatalog) -> None:
    body = '{"title": "Livre", "category": "books", "attributes": {"n": ' + "[" * 100_000 + "]" * 100_000 + "}}"

    response = client.post("/v1/catalog/products", content=body,
                           headers={**HEADERS, "Content-Type": "application/json"})

    assert 400 <= response.status_code < 500, response.text[:200]
    assert repo.products == []



CREATE_PRODUCT = """
mutation CreateProduct($input: ProductInput!) {
  createProduct(input: $input) { id sku status inStock price { amount currency } }
}
"""


def test_graphql_writer_creates_product_with_the_same_offer_and_stock(
    client: TestClient, repo: InMemoryCatalog,
) -> None:
    response = client.post("/v1/catalog/graphql", headers={**HEADERS, "X-User-Role": Role.CATALOG_MANAGER}, json={
        "query": CREATE_PRODUCT,
        "variables": {"input": {"title": "Livre", "category": "books", "priceGbp": "10.00", "initialStock": 0}},
    })

    [product] = repo.products
    assert response.json() == {"data": {"createProduct": {
        "id": product.id, "sku": product.sku, "status": "active", "inStock": False,
        "price": {"amount": "10.00", "currency": "GBP"},
    }}}


@pytest.mark.parametrize(("headers", "code"), [
    ({}, "UNAUTHENTICATED"),
    ({**HEADERS, "X-User-Role": Role.SERVICE_ACCOUNT}, "FORBIDDEN"),
    ({**HEADERS, "X-User-Role": Role.CUSTOMER}, "FORBIDDEN"),
])
def test_graphql_creation_has_access_error_codes(
    client: TestClient, repo: InMemoryCatalog, headers: dict[str, str], code: str,
) -> None:
    response = client.post("/v1/catalog/graphql", headers=headers, json={
        "query": CREATE_PRODUCT,
        "variables": {"input": {"title": "", "category": "books", "priceGbp": "0.00", "initialStock": -1}},
    })

    assert response.status_code == 200
    [error] = response.json()["errors"]
    assert error["extensions"]["code"] == code
    assert not repo.products and not repo.offers


def test_graphql_batch_is_rejected_without_writing(client: TestClient, repo: InMemoryCatalog) -> None:
    operation = {
        "query": CREATE_PRODUCT,
        "variables": {"input": {"title": "Livre", "category": "books", "priceGbp": "10.00", "initialStock": 0}},
    }

    response = client.post("/v1/catalog/graphql", headers=HEADERS, json=[operation, operation])

    assert 400 <= response.status_code < 500, response.text
    assert not repo.products and not repo.offers


@pytest.mark.parametrize(("field", "value"), [
    ("price_gbp", 12.50),
    ("price_gbp", "0.00"),
    ("price_gbp", "12.500"),
    ("price_gbp", "92233720368547758.08"),
    ("initial_stock", -1),
    ("initial_stock", True),
    ("initial_stock", "1"),
    ("initial_stock", 2**31),
])
def test_invalid_initial_price_or_stock_is_rejected(
    client: TestClient, repo: InMemoryCatalog, field: str, value: Any,
) -> None:
    response = client.post("/v1/catalog/products", headers=HEADERS, json={**book({}), field: value})

    assert response.status_code == 422, response.text
    assert not repo.products and not repo.offers
