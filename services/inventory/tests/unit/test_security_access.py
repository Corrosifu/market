"""Sécurité de inventory : déclaration OpenAPI, identité absente, rôles inconnus et routes internes.

Les rôles autorisés ou refusés en lecture, en écriture et à la suppression sont déjà vérifiés par
`test_stock_reads.py`, `test_stock_update.py` et `test_stock_delete.py` : ils ne sont pas répétés ici.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from market_inventory.domain.model import Reservation, ReservedLine, Status
from market_inventory.main import create_app

PROTECTED = {
    ("get", "/v1/inventory"), ("get", "/v1/inventory/{sku}"), ("put", "/v1/inventory/{sku}"),
    ("delete", "/v1/inventory/{sku}"),
}
INTERNAL = {
    ("post", "/v1/reservations"), ("post", "/v1/reservations/{order_id}/confirm"),
    ("post", "/v1/reservations/{order_id}/release"),
}
PUBLIC = {("get", "/healthz"), ("get", "/readyz")}


def test_openapi_declares_bearer_on_every_protected_route_and_only_there() -> None:
    document = create_app().openapi()
    operations = {(method, path) for path, item in document["paths"].items() for method in item}

    assert operations == PROTECTED | INTERNAL | PUBLIC, "route nouvelle : la classer protégée, interne ou publique"
    assert document["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    for method, path in PROTECTED:
        assert document["paths"][path][method]["security"] == [{"HTTPBearer": []}], (method, path)
    for method, path in INTERNAL | PUBLIC:
        assert "security" not in document["paths"][path][method], (method, path)
    for method, path in INTERNAL:
        assert "Route interne" in document["paths"][path][method]["description"], (method, path)


PROTECTED_CALLS = [
    ("GET", "/v1/inventory"), ("GET", "/v1/inventory/a"), ("PUT", "/v1/inventory/a"), ("DELETE", "/v1/inventory/a"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED_CALLS)
@pytest.mark.parametrize("headers", [{}, {"X-User-Id": "user"}, {"X-User-Role": "admin"}])
def test_every_protected_route_requires_both_identity_headers(method: str, path: str, headers: dict[str, str]) -> None:
    response = TestClient(create_app()).request(method, path, json={"available": 1}, headers=headers)

    assert response.status_code == 401, response.text


@pytest.mark.parametrize("role", ["ADMIN", "Ops", "visitor", "anonymous"])
@pytest.mark.parametrize(("method", "path"), PROTECTED_CALLS)
def test_role_names_are_matched_exactly_on_every_protected_route(method: str, path: str, role: str) -> None:
    response = TestClient(create_app()).request(
        method, path, json={"available": 1}, headers={"X-User-Id": "user", "X-User-Role": role},
    )

    assert response.status_code == 403, response.text


@pytest.mark.parametrize("headers", [{}, {"X-User-Id": "shopper", "X-User-Role": "client"}])
def test_reservation_routes_read_no_identity_so_the_gateway_404_is_their_only_barrier(
    headers: dict[str, str],
) -> None:
    """Défaut de défense en profondeur, voir `docs/preuves/securite-matrice.md`.

    Le service ne contrôle ni l'identité ni le rôle sur `/v1/reservations` : seul le gateway le protège (404,
    `location = /v1/reservations`). Si ce test passe au rouge parce qu'un contrôle de compte de service a été
    ajouté, le remplacer par des tests 401 et 403 (et envoyer `X-User-Role: service_account` depuis order).
    """
    app = create_app()
    reserved = Reservation("ORD_1", Status.RESERVED, (ReservedLine("SKU-1", 1, None),))
    app.state.inventory = SimpleNamespace(
        reserve=AsyncMock(return_value=reserved), finish=AsyncMock(return_value=None),
    )
    client = TestClient(app)

    created = client.post(
        "/v1/reservations", json={"order_id": "ORD_1", "lines": [{"sku": "SKU-1", "quantity": 1}]}, headers=headers,
    )
    released = client.post("/v1/reservations/ORD_1/release", headers=headers)

    assert created.status_code == 201, created.text
    assert released.status_code == 204, released.text
