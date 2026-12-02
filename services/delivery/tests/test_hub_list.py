from market_delivery.domain.model import Hub

from .test_api import client_for


def test_hub_list_returns_held_places_and_persisted_status(repository):
    repository.hubs["HUB-TEST-10"] = Hub("HUB-TEST-10", 10, 9, "SATURATED")
    client = client_for(repository)
    assert client.get("/v1/hubs", headers={"X-User-Id": "c", "X-User-Role": "customer"}).status_code == 403
    result = client.get("/v1/hubs", headers={"X-User-Id": "staff", "X-User-Role": "service_account"})
    assert result.status_code == 200
    assert result.json() == {"items": [
        {"hub_id": "HUB-LOC-1", "capacity": 300, "held": 0, "status": "OPEN"},
        {"hub_id": "HUB-TEST-10", "capacity": 10, "held": 9, "status": "SATURATED"},
    ]}
