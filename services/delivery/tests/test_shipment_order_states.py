from datetime import UTC, datetime

from market_delivery.domain.model import Shipment, Status

from .test_api import client_for


def test_bulk_shipment_states_combine_sellers_by_order(repository):
    groups = {
        "preparing": [Status.PACKED, Status.PICKING],
        "partial": [Status.CREATED, Status.DELIVERED],
        "transit": [Status.AT_HUB, Status.PICKING],
        "delivered": [Status.DELIVERED, Status.DELIVERED],
        "failed": [Status.FAILED_ATTEMPT, Status.IN_TRANSIT],
        "returned": [Status.RETURNED, Status.DELIVERED],
    }
    now = datetime(2026, 1, 1, tzinfo=UTC)
    for order_id, statuses in groups.items():
        for number, status in enumerate(statuses):
            shipment_id = f"{order_id}-{number}"
            repository.shipments[shipment_id] = Shipment(
                shipment_id, order_id, "customer", str(number), status, None, now, now,
            )
    client = client_for(repository)
    headers = {"X-User-Id": "staff", "X-User-Role": "service_account"}
    result = client.get("/v1/shipments/by-orders", params={"order_ids": ",".join(groups) + ",absent"}, headers=headers)
    assert result.status_code == 200
    assert {item["order_id"]: item["state"] for item in result.json()["items"]} == {
        "preparing": "PREPARING", "partial": "PREPARING", "transit": "IN_TRANSIT",
        "delivered": "DELIVERED", "failed": "FAILED", "returned": "FAILED",
    }


def test_bulk_shipment_reads_require_internal_role_and_at_most_50_order_ids(repository):
    client = client_for(repository)
    path = "/v1/shipments/by-orders"
    analyst = {"X-User-Id": "staff", "X-User-Role": "analyst"}
    ids = ",".join(str(i) for i in range(50))
    assert client.get(path, params={"order_ids": ids}, headers=analyst).json() == {"items": []}
    assert client.get(path, params={"order_ids": ids + ",extra"}, headers=analyst).status_code == 422
    assert client.get(path, params={"order_ids": "valid, ,extra"}, headers=analyst).status_code == 422
    assert client.get(path, headers={"X-User-Id": "c", "X-User-Role": "customer"}).status_code == 403
