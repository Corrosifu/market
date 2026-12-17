"""Sécurité de delivery : déclaration OpenAPI, identité absente, rôles inconnus et route interne.

Les refus de rôle sur les événements et les hubs, la lecture de l'expédition d'un autre client (404) et les rôles
autorisés sont déjà vérifiés par `test_api.py`, `test_hub_list.py`, `test_shipment_delays.py` et
`test_shipment_order_states.py` : ils ne sont pas répétés ici.
"""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from market_delivery.application.service import DeliveryService
from market_delivery.main import app, create_app

PROTECTED = {
    ("get", "/v1/orders/{order_id}/shipments"), ("get", "/v1/shipments/delays"), ("get", "/v1/shipments/by-orders"),
    ("get", "/v1/shipments/{shipment_id}"), ("post", "/v1/shipments/{shipment_id}/events"),
    ("post", "/v1/hubs/assign"), ("get", "/v1/hubs"), ("get", "/v1/hubs/{hub_id}"),
    ("post", "/v1/hubs/{hub_id}/assign"),
}
INTERNAL = {("post", "/v1/shipments")}
PUBLIC = {("get", "/healthz"), ("get", "/readyz")}


def test_openapi_declares_bearer_on_every_protected_route_and_only_there() -> None:
    document = app.openapi()
    operations = {(method, path) for path, item in document["paths"].items() for method in item}

    assert operations == PROTECTED | INTERNAL | PUBLIC, "route nouvelle : la classer protégée, interne ou publique"
    assert document["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    for method, path in PROTECTED:
        assert document["paths"][path][method]["security"] == [{"HTTPBearer": []}], (method, path)
    for method, path in INTERNAL | PUBLIC:
        assert "security" not in document["paths"][path][method], (method, path)
    assert "Route interne" in document["paths"]["/v1/shipments"]["post"]["description"]


def call(client: TestClient, method: str, path: str, headers: dict[str, str]):
    return client.request(method, path, headers=headers, json={"event_id": str(uuid4()), "status": "PICKING",
                                                               "preferred_hub": "HUB-TEST-10"})


CALLS = [
    ("GET", "/v1/orders/order-a/shipments"), ("GET", "/v1/shipments/delays"),
    ("GET", "/v1/shipments/by-orders?order_ids=order-a"), ("GET", "/v1/shipments/s1"),
    ("POST", "/v1/shipments/s1/events"), ("POST", "/v1/hubs/assign"), ("GET", "/v1/hubs"),
    ("GET", "/v1/hubs/HUB-TEST-10"), ("POST", "/v1/hubs/HUB-TEST-10/assign"),
]


@pytest.fixture
def client(repository) -> TestClient:
    application = create_app()
    application.state.service = DeliveryService(repository)
    application.state.repository = repository
    return TestClient(application)


@pytest.mark.parametrize(("method", "path"), CALLS)
@pytest.mark.parametrize("headers", [{}, {"X-User-Id": "user"}, {"X-User-Role": "ops"}])
def test_every_protected_route_requires_both_identity_headers(client, repository, method, path, headers):
    assert call(client, method, path, headers).status_code == 401
    assert repository.commits == 0


@pytest.mark.parametrize("role", ["OPS", "Logistics", "visitor", "anonymous"])
@pytest.mark.parametrize(("method", "path"), CALLS)
def test_role_names_are_matched_exactly_on_every_protected_route(client, repository, method, path, role):
    assert call(client, method, path, {"X-User-Id": "user", "X-User-Role": role}).status_code == 403
    assert repository.commits == 0


@pytest.mark.parametrize("headers", [{}, {"X-User-Id": "shopper", "X-User-Role": "client"}])
def test_shipment_creation_reads_no_identity_so_the_gateway_404_is_its_only_barrier(client, repository, headers):
    """Défaut de défense en profondeur, voir `docs/preuves/securite-matrice.md`.

    Le service ne contrôle ni l'identité ni le rôle sur `POST /v1/shipments` : seul le gateway le protège (404,
    `location = /v1/shipments`). Si ce test passe au rouge parce qu'un contrôle de compte de service a été ajouté,
    le remplacer par des tests 401 et 403 (et envoyer `X-User-Role: service_account` depuis order).
    """
    body = {"order_id": "order-x", "customer_id": "victim",
            "lines": [{"sku": "sku-a", "seller_id": "seller-a", "quantity": 1}]}

    response = client.post("/v1/shipments", json=body, headers=headers)

    assert response.status_code == 201, response.text
    assert [shipment.customer_id for shipment in repository.shipments.values()] == ["victim"]
