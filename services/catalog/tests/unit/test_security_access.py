"""Sécurité du catalogue : déclaration OpenAPI, rôles inconnus et gestion d'un produit d'un autre vendeur.

Les refus 401 et 403 des écritures REST, des mutations GraphQL et de `/prices` sont déjà vérifiés par
`test_rest_access.py`, `test_graphql_errors.py` et `test_promotions_api.py` : ils ne sont pas répétés ici.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from market_catalog.domain.model import Product, ProductStatus
from market_catalog.main import create_app
from market_catalog.openapi import openapi_document
from market_catalog.settings import CatalogSettings
from market_common.roles import Role
from pydantic import SecretStr

PROTECTED = {
    ("get", "/v1/catalog/prices"), ("post", "/v1/catalog/products"),
    ("patch", "/v1/catalog/products/{id}"), ("delete", "/v1/catalog/products/{id}"),
    ("post", "/v1/catalog/products/{id}/archive"), ("post", "/v1/catalog/products/{id}/restore"),
    ("put", "/v1/catalog/products/{id}/promotion"), ("delete", "/v1/catalog/products/{id}/promotion"),
}
PUBLIC = {
    ("get", "/healthz"), ("get", "/readyz"), ("get", "/v1/catalog/categories"),
    ("get", "/v1/catalog/categories/{name}/schema"), ("get", "/v1/catalog/products"),
    ("get", "/v1/catalog/products/{id}"),
}
GRAPHQL = ("post", "/v1/catalog/graphql")


def test_openapi_declares_bearer_on_every_protected_route_and_only_there() -> None:
    document = openapi_document()
    operations = {(method, path) for path, item in document["paths"].items() for method in item}

    assert operations == PROTECTED | PUBLIC | {GRAPHQL}, "route nouvelle : la classer protégée ou publique"
    assert document["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    for method, path in PROTECTED:
        assert document["paths"][path][method]["security"] == [{"HTTPBearer": []}], (method, path)
    for method, path in PUBLIC:
        assert "security" not in document["paths"][path][method], (method, path)
    # Les requêtes GraphQL sont publiques, les mutations exigent un rôle : la sécurité y est facultative.
    assert document["paths"][GRAPHQL[1]][GRAPHQL[0]]["security"] == [{}, {"HTTPBearer": []}]


@pytest.fixture
def client() -> TestClient:
    settings = CatalogSettings(mongo_url=SecretStr("mongodb://unused.invalid/catalog"), environment="test")
    return TestClient(create_app(settings), raise_server_exceptions=False)


@pytest.mark.parametrize("role", ["ADMIN", "Seller", "visitor", "anonymous"])
@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/v1/catalog/prices?skus=SKU-1"), ("POST", "/v1/catalog/products"),
    ("PATCH", "/v1/catalog/products/absent"), ("DELETE", "/v1/catalog/products/absent"),
    ("POST", "/v1/catalog/products/absent/archive"), ("POST", "/v1/catalog/products/absent/restore"),
    ("PUT", "/v1/catalog/products/absent/promotion"), ("DELETE", "/v1/catalog/products/absent/promotion"),
])
def test_role_names_are_matched_exactly_on_every_protected_route(
    client: TestClient, method: str, path: str, role: str,
) -> None:
    response = client.request(method, path, json={}, headers={"X-User-Role": role, "X-User-Id": "someone"})

    assert response.status_code == 403, response.text


class OneProductCatalog:
    """Un produit du vendeur A, ni MongoDB ni Docker : seules les lectures et l'archivage sont utilisés."""

    def __init__(self) -> None:
        self.product = Product(id="PRD_A", title="Produit de A", category="books", seller_id="seller-a",
                               created_at=datetime(2026, 11, 15, tzinfo=UTC), sku=None)
        self.lock = asyncio.Lock()

    def product_write_lock(self, product_id: str) -> asyncio.Lock:
        return self.lock

    async def find_product(self, product_id: str, *, include_archived: bool) -> Product | None:
        return self.product if product_id == self.product.id else None

    async def set_product_status(self, product_id: str, status: ProductStatus) -> None:
        self.product = replace(self.product, status=status)


def test_a_catalog_writer_can_archive_another_sellers_product_by_rest_and_graphql(client: TestClient) -> None:
    """Limite assumée (ADR 0005, amendement du 2026-12-11) : pas de contrôle de propriété sur les produits.

    Ce test fige le comportement réel : s'il passe au rouge parce qu'un cloisonnement par vendeur a été ajouté,
    il faut le remplacer par un test 404 ou 403, pas le supprimer.
    """
    repo = OneProductCatalog()
    client.app.state.catalog = repo  # type: ignore[attr-defined]
    seller_b = {"X-User-Role": Role.SELLER, "X-User-Id": "seller-b"}
    customer = {"X-User-Role": Role.CUSTOMER, "X-User-Id": "customer-1"}

    assert client.post("/v1/catalog/products/PRD_A/archive", headers=customer).status_code == 403
    assert repo.product.status == "active"

    rest = client.post("/v1/catalog/products/PRD_A/archive", headers=seller_b)
    assert rest.status_code == 200, rest.text
    assert rest.json() == {"id": "PRD_A", "status": "inactive"}

    repo.product = replace(repo.product, status="active")
    mutation = {"query": 'mutation { archiveProduct(id: "PRD_A") { id status } }'}
    graphql = client.post("/v1/catalog/graphql", json=mutation, headers=seller_b)
    assert graphql.status_code == 200 and "errors" not in graphql.json(), graphql.text
    assert repo.product.status == "inactive"
