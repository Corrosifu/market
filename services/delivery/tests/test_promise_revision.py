from datetime import UTC, datetime
from uuid import uuid4

import pytest
from market_delivery.application.service import DeliveryService
from market_delivery.domain.model import Event, Line, Status

pytestmark = pytest.mark.anyio
LINES = (Line("sku", 1, "seller"),)


async def test_same_saturation_alert_keeps_one_revision(repository):
    service = DeliveryService(repository)
    shipment = (await service.create("order-a", "customer", LINES))[0]
    [initial] = await repository.promises(shipment["id"])
    event_id = uuid4()

    await service.apply_alert(event_id, shipment["hub_id"])
    await service.apply_alert(event_id, shipment["hub_id"])

    original, revision = await repository.promises(shipment["id"])
    assert original == initial
    assert revision.version == 2 and revision.reason == "HUB_SATURATED" and revision.source_event_id == event_id
    assert (revision.promised_from, revision.promised_to, revision.basis_n) == (
        initial.promised_from, initial.promised_to, initial.basis_n,
    )
    assert revision.made_at >= original.made_at


async def test_distinct_saturation_alert_keeps_latest_saturation_revision(repository):
    service = DeliveryService(repository)
    shipment = (await service.create("order-a", "customer", LINES))[0]
    hub_id = shipment["hub_id"]
    first, second = uuid4(), uuid4()

    await service.apply_alert(first, hub_id)
    await service.apply_alert(second, hub_id)

    assert repository.processed_alerts == {str(first): hub_id, str(second): hub_id}
    assert [promise.source_event_id for promise in await repository.promises(shipment["id"])] == [None, first]


@pytest.mark.parametrize("terminal", [Status.DELIVERED, Status.RETURNED])
async def test_saturation_alert_skips_terminal_shipments(repository, terminal):
    service = DeliveryService(repository)
    shipment = (await service.create("order-a", "customer", LINES))[0]
    open_shipment = (await service.create("order-b", "customer", LINES))[0]
    for status in (Status.PICKING, Status.PACKED, Status.HANDED_TO_CARRIER, Status.IN_TRANSIT, Status.AT_HUB,
                   Status.OUT_FOR_DELIVERY, terminal):
        assert (await service.apply_event(Event(str(uuid4()), shipment["id"], status, datetime.now(UTC)))).code == 200

    await service.apply_alert(uuid4(), shipment["hub_id"])

    assert [promise.version for promise in await repository.promises(shipment["id"])] == [1]
    assert [promise.version for promise in await repository.promises(open_shipment["id"])] == [1, 2]
