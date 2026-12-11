import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from market_delivery.application.service import DeliveryService
from market_delivery.domain.model import Hub, Shipment, Status
from market_delivery.main import create_app
from market_delivery.openapi import export


def client_for(repository):
    app = create_app()
    app.state.service = DeliveryService(repository)
    app.state.repository = repository
    return TestClient(app)


def create(client):
    response = client.post("/v1/shipments", json={"order_id": "order-a", "customer_id": "customer-a",
                          "lines": [{"sku": "sku-a", "seller_id": "seller-a", "quantity": 1}]})
    assert response.status_code == 201
    return response.json()[0]["id"]


def test_other_customer_cannot_read_shipments(repository):
    client = client_for(repository)
    shipment = create(client)
    for path in ("/v1/orders/order-a/shipments", f"/v1/shipments/{shipment}"):
        assert client.get(path).status_code == 401
        assert client.get(path, headers={"X-User-Id": "other", "X-User-Role": "client"}).status_code == 404
        assert client.get(path, headers={"X-User-Id": "customer-a", "X-User-Role": "client"}).status_code == 200
        assert client.get(path, headers={"X-User-Id": "other", "X-User-Role": "ops"}).status_code == 200
    assert client.get("/v1/shipments/unknown", headers={"X-User-Id": "ops", "X-User-Role": "ops"}).status_code == 404


def test_imported_shipment_detail_has_an_empty_promise_list(repository):
    imported_at = datetime(2026, 5, 1, tzinfo=UTC)
    shipment = Shipment("importée", "order-a", "customer-a", "seller-a", Status.DELIVERED,
                        None, imported_at, imported_at)
    repository.shipments[shipment.id] = shipment
    response = client_for(repository).get(f"/v1/shipments/{shipment.id}",
                                          headers={"X-User-Id": "customer-a", "X-User-Role": "client"})

    assert response.status_code == 200
    assert response.json()["promises"] == []


def test_ops_guard_precedes_event_or_hub_write_and_api_uses_same_event_deduplication(repository):
    client = client_for(repository)
    shipment = create(client)
    client_headers = {"X-User-Id": "customer-a", "X-User-Role": "client"}
    ops_headers = {"X-User-Id": "ops", "X-User-Role": "ops"}
    event = {"event_id": str(uuid4()), "status": "PICKING"}
    before = repository.commits
    assert client.post(f"/v1/shipments/{shipment}/events", headers=client_headers, json=event).status_code == 403
    assert client.post("/v1/hubs/HUB-TEST-10/assign", headers=client_headers).status_code == 403
    assert client.get("/v1/hubs/HUB-TEST-10", headers=client_headers).status_code == 403
    assert repository.commits == before and repository.hubs["HUB-TEST-10"].occupied == 0
    first = client.post(f"/v1/shipments/{shipment}/events", headers=ops_headers, json=event)
    assert first.status_code == 200
    assert client.post(f"/v1/shipments/{shipment}/events", headers=ops_headers, json=event).json() == first.json()
    invalid = {"event_id": str(uuid4()), "status": "DELIVERED"}
    assert client.post(f"/v1/shipments/{shipment}/events", headers=ops_headers, json=invalid).status_code == 409
    detail = client.get(f"/v1/shipments/{shipment}", headers=ops_headers).json()
    assert [r["status"] for r in detail["history"]] == ["CREATED", "PICKING"]
    assert client.post("/v1/hubs/HUB-TEST-10/assign", headers=ops_headers).json() == {
        "hub_id": "HUB-TEST-10", "capacity": 10, "occupied": 1}
    for field, value in [("quantity", 0), ("quantity", True), ("seller_id", "")]:
        line = {"sku": "sku", "seller_id": "seller", "quantity": 1, field: value}
        assert client.post("/v1/shipments", json={"order_id": "invalid", "customer_id": "c",
                                               "lines": [line]}).status_code == 422


def test_committed_openapi_matches_app(tmp_path):
    destination = tmp_path / "delivery.json"
    export(destination)
    contract = Path(__file__).resolve().parents[3] / "contracts/openapi/delivery.json"
    assert destination.read_bytes() == contract.read_bytes()
    assert b"\r" not in destination.read_bytes()
    paths = json.loads(destination.read_bytes())["paths"]
    operation = paths["/v1/hubs/assign"]["post"]
    assert set(operation["responses"]) == {"200", "401", "403", "404", "409", "422"}


def test_assign_prefers_open_hub_and_reroutes_saturated_to_neighbour(repository):
    client = client_for(repository)
    preferred, first, second = "HUB-TEST-10", "HUB-LOC-1", "HUB-REG-1"
    repository.hubs[second] = Hub(second, 1000, 0)
    repository.links[preferred] = [second, first]
    body = {"preferred_hub": preferred}
    headers = {"X-User-Id": "ops", "X-User-Role": "ops"}
    path = "/v1/hubs/assign"

    assert client.post(path, json=body, headers={**headers, "X-User-Role": "client"}).status_code == 403
    assert not repository.manual
    response = client.post(path, json=body, headers=headers)
    assert response.status_code == 200
    assert response.json() == {"hub_id": preferred, "occupied": 1, "capacity": 10}

    repository.hubs[preferred] = replace(repository.hubs[preferred], status="SATURATED")
    assert client.get(f"/v1/hubs/{preferred}", headers=headers).json()["status"] == "SATURATED"
    assert client.post(f"/v1/hubs/{preferred}/assign", headers=headers).status_code == 409
    response = client.post(path, json=body, headers=headers)
    assert response.status_code == 200
    assert response.json() == {"hub_id": first, "occupied": 1, "capacity": 300}
    assert repository.manual == [preferred, first]


def test_assign_without_room_anywhere_is_409(repository):
    client = client_for(repository)
    headers = {"X-User-Id": "ops", "X-User-Role": "ops"}
    preferred, neighbour = "HUB-TEST-10", "HUB-LOC-1"
    repository.links[preferred] = [neighbour]
    repository.hubs[preferred] = Hub(preferred, 10, 10)
    repository.hubs[neighbour] = Hub(neighbour, 300, 0, "SATURATED")
    path = "/v1/hubs/assign"

    assert client.post(path, json={"preferred_hub": "H" * 65}, headers=headers).status_code == 422
    assert repository.commits == 0
    assert client.post(path, json={"preferred_hub": preferred}, headers=headers).status_code == 409
    assert client.post(path, json={"preferred_hub": "H" * 64}, headers=headers).status_code == 404
    assert not repository.manual


@pytest.mark.parametrize("path, body", [
    ("/v1/shipments", {"order_id": "o\x00", "customer_id": "c",
                       "lines": [{"sku": "sku", "seller_id": "seller", "quantity": 1}]}),
    ("/v1/shipments", {"order_id": "o", "customer_id": "c\x00",
                       "lines": [{"sku": "sku", "seller_id": "seller", "quantity": 1}]}),
    ("/v1/shipments", {"order_id": "o", "customer_id": "c",
                       "lines": [{"sku": "sku\x00", "seller_id": "seller", "quantity": 1}]}),
    ("/v1/shipments", {"order_id": "o", "customer_id": "c",
                       "lines": [{"sku": "sku", "seller_id": "seller\x00", "quantity": 1}]}),
    ("/v1/shipments/s/events", {"event_id": str(uuid4()), "status": "PICKING", "hub_id": "h\x00"}),
    ("/v1/hubs/HUB-TEST-10/assign", {"shipment_id": "s\x00"}),
])
def test_nul_in_request_strings_is_rejected_before_database_access(repository, path, body):
    response = client_for(repository).post(path, json=body, headers={"X-User-Id": "ops", "X-User-Role": "ops"})
    assert response.status_code == 422
    assert repository.commits == 0 and not repository.shipments


def test_changed_creation_body_returns_409_without_taking_another_place(repository):
    client = client_for(repository)
    shipment = create(client)
    response = client.post("/v1/shipments", json={"order_id": "order-a", "customer_id": "customer-a",
                           "lines": [{"sku": "sku-a", "seller_id": "seller-a", "quantity": 2}]})
    assert response.status_code == 409 and "différentes" in response.json()["detail"]
    assert list(repository.shipments) == [shipment] and repository.hubs["HUB-LOC-1"].occupied == 1


@pytest.mark.parametrize("role", ["client", "customer"])
def test_customer_aliases_can_only_read_their_own_shipments(repository, role):
    client = client_for(repository)
    shipment = create(client)
    for path in ("/v1/orders/order-a/shipments", f"/v1/shipments/{shipment}"):
        assert client.get(path, headers={"X-User-Id": "customer-a", "X-User-Role": role}).status_code == 200
        assert client.get(path, headers={"X-User-Id": "other", "X-User-Role": role}).status_code == 404


@pytest.mark.parametrize("role", ["seller", "catalog_manager"])
def test_catalog_aliases_cannot_read_even_matching_shipment_owner(repository, role):
    client = client_for(repository)
    shipment = create(client)
    headers = {"X-User-Id": "customer-a", "X-User-Role": role}
    assert client.get("/v1/orders/order-a/shipments", headers=headers).status_code == 403
    assert client.get(f"/v1/shipments/{shipment}", headers=headers).status_code == 403


@pytest.mark.parametrize("role,can_write", [
    ("ops", True), ("logistics", True), ("admin", True), ("analyst", False), ("service_account", False),
])
def test_internal_delivery_read_and_write_permissions(repository, role, can_write):
    client = client_for(repository)
    shipment = create(client)
    headers = {"X-User-Id": "staff", "X-User-Role": role}
    assert client.get("/v1/orders/order-a/shipments", headers=headers).status_code == 200
    assert client.get(f"/v1/shipments/{shipment}", headers=headers).status_code == 200
    assert client.get("/v1/hubs/HUB-TEST-10", headers=headers).status_code == 200
    event = {"event_id": str(uuid4()), "status": "PICKING"}
    assert client.post(f"/v1/shipments/{shipment}/events", headers=headers, json=event).status_code == (
        200 if can_write else 403
    )
    assert client.post("/v1/hubs/HUB-TEST-10/assign", headers=headers).status_code == (200 if can_write else 403)
