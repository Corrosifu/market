from datetime import UTC, datetime, timedelta

from market_delivery.application.service import DeliveryService
from market_delivery.config import Settings
from market_delivery.domain.model import Event, Shipment, Status

from .test_api import client_for

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def test_shipment_delays_return_at_most_the_hundred_oldest_rows(repository):
    client = client_for(repository)
    client.app.state.service = DeliveryService(repository, clock=lambda: NOW)
    for index in range(100, -1, -1):
        created_at = NOW - timedelta(hours=4) + timedelta(seconds=index)
        name = f"shipment-{index:03d}"
        repository.shipments[name] = Shipment(name, name, "customer", "seller", Status.CREATED, None, created_at, NOW)

    headers = {"X-User-Id": "staff", "X-User-Role": "analyst"}
    result = client.get("/v1/shipments/delays", headers=headers)
    assert result.status_code == 200
    assert [row["shipment_id"] for row in result.json()["items"]] == [
        f"shipment-{index:03d}" for index in range(100)
    ]


def test_shipment_delays_use_latest_event_and_floor_elapsed_minutes(repository):
    client = client_for(repository)
    threshold = Settings.model_validate({"DELIVERY_DB_PASSWORD": "test", "SHIPMENT_DELAY_MINUTES": 30})
    service = DeliveryService(repository, shipment_delay_minutes=threshold.shipment_delay_minutes, clock=lambda: NOW)
    client.app.state.service = service
    old = NOW - timedelta(minutes=90)
    for name, status, age in (
        ("delayed", Status.IN_TRANSIT, 1859),
        ("boundary", Status.CREATED, 1800),
        ("recent", Status.PACKED, 1799),
        ("delivered", Status.DELIVERED, 3600),
        ("returned", Status.RETURNED, 3600),
    ):
        repository.shipments[name] = Shipment(name, name, "customer", "seller", status, None, old, NOW)
        repository.events[name] = [
            Event(name + "-old", name, Status.CREATED, old),
            Event(name, name, status, NOW - timedelta(seconds=age)),
        ]

    headers = {"X-User-Id": "staff", "X-User-Role": "analyst"}
    result = client.get("/v1/shipments/delays", headers=headers)
    assert result.status_code == 200
    payload = result.json()
    assert payload["threshold_minutes"] == 30
    assert [(item["shipment_id"], item["delay_minutes"]) for item in payload["items"]] == [
        ("delayed", 30), ("boundary", 30),
    ]
    item = payload["items"][0]
    assert item["hub_id"] is None and item["status"] == "IN_TRANSIT"
    assert datetime.fromisoformat(item["last_event_at"]) == NOW - timedelta(seconds=1859)
    assert client.get("/v1/shipments/delays?threshold_minutes=31", headers=headers).json() == {
        "items": [], "threshold_minutes": 31,
    }
    assert client.get("/v1/shipments/delays", headers={"X-User-Id": "c", "X-User-Role": "client"}).status_code == 403
