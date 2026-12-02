"""Contrôle du rôle sur `POST /v1/catalog/products`, avant le corps et avant toute base (application non démarrée :
aucun dépôt n'existe, un accès à MongoDB ferait échouer la requête)."""
from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from market_catalog.main import create_app
from market_catalog.settings import CatalogSettings
from market_common.roles import Role
from pydantic import SecretStr


@pytest.fixture
def client() -> TestClient:
    settings = CatalogSettings(mongo_url=SecretStr("mongodb://unused.invalid/catalog"), environment="test")
    return TestClient(create_app(settings), raise_server_exceptions=False)


@pytest.mark.parametrize(("headers", "expected"), [
    ({}, 401),
    ({"X-User-Role": Role.ADMIN}, 401),
    ({"X-User-Role": "", "X-User-Id": "user"}, 401),
    ({"X-User-Role": Role.CUSTOMER, "X-User-Id": "user"}, 403),
    ({"X-User-Role": Role.OPS, "X-User-Id": "user"}, 403),
    ({"X-User-Role": Role.SERVICE_ACCOUNT, "X-User-Id": "user"}, 403),
])
@pytest.mark.parametrize("body", [
    {"title": "Livre", "category": "books", "price_gbp": "12.50", "initial_stock": 0,
     "attributes": {"author": "A", "isbn": "9782070409189"}},
    {"title": "", "category": {"$ne": None}, "attributes": {"$where": "1"}},
    {},
])
def test_unprivileged_creation_is_refused_before_validation_and_storage(
    client: TestClient, headers: dict[str, str], body: dict[str, Any], expected: int
) -> None:
    response = client.post("/v1/catalog/products", json=body, headers=headers)

    assert response.status_code == expected, response.text
    assert isinstance(response.json()["detail"], str)


@pytest.mark.parametrize(("method", "suffix"), [
    ("PATCH", ""), ("POST", "/archive"), ("POST", "/restore"), ("DELETE", ""),
])
def test_management_routes_require_identity_then_catalog_writer(
    client: TestClient, method: str, suffix: str,
) -> None:
    path = "/v1/catalog/products/absent" + suffix
    forbidden = {"X-User-Role": Role.CUSTOMER, "X-User-Id": "user"}

    assert client.request(method, path, json={"title": 1}).status_code == 401
    assert client.request(method, path, json={"title": 1}, headers=forbidden).status_code == 403


def test_patch_authentication_and_role_checks_precede_json_validation(client: TestClient) -> None:
    path = "/v1/catalog/products/absent"
    content_type = {"Content-Type": "application/json"}
    auth = {"X-User-Id": "user"}

    assert client.patch(path, content="{", headers=content_type).status_code == 401
    assert client.patch(path, content="{", headers=content_type | auth | {
        "X-User-Role": Role.CUSTOMER,
    }).status_code == 403
    assert client.patch(path, content="{", headers=content_type | auth | {
        "X-User-Role": Role.ADMIN,
    }).status_code == 422


@pytest.mark.parametrize(("headers", "expected"), [
    ({}, 401),
    ({"X-User-Role": Role.SERVICE_ACCOUNT}, 401),
    ({"X-User-Role": "anonymous", "X-User-Id": "anonymous"}, 403),
    ({"X-User-Role": Role.CUSTOMER, "X-User-Id": "customer"}, 403),
    ({"X-User-Role": Role.CATALOG_MANAGER, "X-User-Id": "manager"}, 403),
])
def test_batch_prices_require_an_internal_identity(
    client: TestClient, headers: dict[str, str], expected: int,
) -> None:
    response = client.get("/v1/catalog/prices", params={"skus": "SKU-1"}, headers=headers)

    assert response.status_code == expected, response.text
