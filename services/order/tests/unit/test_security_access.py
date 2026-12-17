"""Sécurité de order : déclaration OpenAPI, rôles inconnus et identité imposée à la création.

Les refus 401 et 403 des lectures et de la création, la lecture de la commande d'un autre client (404) et le
périmètre des listes sont déjà vérifiés par `test_api.py` : ils ne sont pas répétés ici.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from market_common.roles import ORDER_CREATORS
from market_order.domain.models import Reply
from market_order.main import app, create_app

PROTECTED = {
    ("post", "/v1/orders"), ("get", "/v1/orders"), ("get", "/v1/orders/summary"), ("get", "/v1/orders/{order_id}"),
}
PUBLIC = {("get", "/healthz"), ("get", "/readyz"), ("get", "/v1/orders/best-sellers")}


def test_openapi_declares_bearer_on_every_protected_route_and_only_there() -> None:
    document = app.openapi()
    operations = {(method, path) for path, item in document["paths"].items() for method in item}

    assert operations == PROTECTED | PUBLIC, "route nouvelle : la classer protégée ou publique"
    assert document["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    for method, path in PROTECTED:
        assert document["paths"][path][method]["security"] == [{"HTTPBearer": []}], (method, path)
    for method, path in PUBLIC:
        assert "security" not in document["paths"][path][method], (method, path)


@pytest.mark.parametrize("role", ["ADMIN", "Customer", "visitor", "anonymous"])
@pytest.mark.parametrize(("method", "path"), [
    ("POST", "/v1/orders"), ("GET", "/v1/orders"), ("GET", "/v1/orders/summary"), ("GET", "/v1/orders/ORD_1"),
])
def test_role_names_are_matched_exactly_on_every_protected_route(method: str, path: str, role: str) -> None:
    client = TestClient(create_app())

    response = client.request(method, path, json={"lines": []}, headers={"X-User-Id": "someone", "X-User-Role": role})

    assert response.status_code == 403, response.text


@pytest.mark.parametrize("role", sorted(ORDER_CREATORS))
def test_every_order_creator_role_is_accepted_and_the_customer_comes_from_the_gateway_header(role: str) -> None:
    app_under_test = create_app()
    create = AsyncMock(return_value=Reply(201, {"id": "ORD_1", "status": "CONFIRMED"}))
    app_under_test.state.service = SimpleNamespace(create=create)
    body = {"lines": [{"sku": "SKU-1", "quantity": 1}], "customer_id": "victim"}

    response = TestClient(app_under_test).post(
        "/v1/orders", json=body, headers={"X-User-Id": "caller", "X-User-Role": role, "Idempotency-Key": "k1"},
    )

    assert response.status_code == 201, response.text
    assert create.await_args.args[0] == "caller"  # un `customer_id` dans le corps est ignoré
