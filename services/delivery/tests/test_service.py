from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from market_delivery.application.service import DeliveryService
from market_delivery.domain.model import Event, Line, Status

STAMP = datetime(2026, 5, 1, tzinfo=UTC)
LINES = (Line("sku-a", 2, "seller-a"), Line("sku-b", 1, "seller-b"))
pytestmark = pytest.mark.anyio


async def make_shipment(service):
    result = await service.create("order-a", "customer-a", LINES[:1])
    return result[0]["id"]


async def test_shipment_creation_is_idempotent_per_order_and_seller(repository):
    service = DeliveryService(repository, promise_p50_hours=5, promise_p90_hours=12, promise_basis_n=30)
    first = await service.create("order-a", "customer-a", LINES)
    assert len(first) == 2 and {s["seller_id"] for s in first} == {"seller-a", "seller-b"}
    assert all(s["status"] == "CREATED" for s in first)
    assert await service.create("order-a", "customer-a", tuple(reversed(LINES))) == first
    assert len(repository.shipments) == 2 and repository.hubs["HUB-LOC-1"].occupied == 2
    for shipment in repository.shipments.values():
        [promise] = repository.shipment_promises[shipment.id]
        assert promise.version == 1 and promise.reason == "INITIAL" and promise.source_event_id is None
        assert promise.promised_from == shipment.created_at + timedelta(hours=5)
        assert promise.promised_to == shipment.created_at + timedelta(hours=12)
        assert promise.basis_n == 30
    with pytest.raises(ValueError, match="différentes"):
        await service.create("order-a", "customer-a", (Line("sku-other", 1, "seller-a"),))
    assert repository.hubs["HUB-LOC-1"].occupied == 2


async def test_promise_insert_failure_rolls_back_shipment_creation(repository, monkeypatch):
    insert_promise = repository.insert_promise

    async def fail_for_second_shipment(shipment_id, promise):
        if repository.shipments[shipment_id].seller_id == "seller-b":
            raise RuntimeError("Écriture de la promesse interrompue")
        await insert_promise(shipment_id, promise)

    monkeypatch.setattr(repository, "insert_promise", fail_for_second_shipment)
    with pytest.raises(RuntimeError, match="Écriture de la promesse"):
        await DeliveryService(repository).create("order-a", "customer-a", LINES)

    assert not repository.shipments
    assert not repository.events
    assert not repository.shipment_promises
    assert repository.hubs["HUB-LOC-1"].occupied == 0


async def test_duplicate_event_id_is_applied_once_and_replays_first_outcome(repository):
    service = DeliveryService(repository)
    shipment = await make_shipment(service)
    event = Event(str(uuid4()), shipment, Status.PICKING, STAMP)
    first = await service.apply_event(event)
    assert first.code == 200 and first.body["status"] == "PICKING"
    assert await service.apply_event(event) == first
    refused = Event(str(uuid4()), shipment, Status.DELIVERED, STAMP)
    original = await service.apply_event(refused)
    assert original.code == 409
    await service.apply_event(Event(str(uuid4()), shipment, Status.PACKED, STAMP))
    assert await service.apply_event(refused) == original
    assert [e.status for e in repository.events[shipment]].count(Status.PICKING) == 1
    assert len(repository.events[shipment]) == 3  # CREATED, PICKING, PACKED : pas d'historique du refus.


@pytest.mark.parametrize("terminal", [Status.DELIVERED, Status.RETURNED])
async def test_terminal_status_releases_hub_place_once(repository, terminal):
    service = DeliveryService(repository)
    shipment = await make_shipment(service)
    chain = [Status.PICKING, Status.PACKED, Status.HANDED_TO_CARRIER, Status.IN_TRANSIT,
             Status.AT_HUB, Status.OUT_FOR_DELIVERY, terminal]
    for status in chain:
        event = Event(str(uuid4()), shipment, status, STAMP)
        first = await service.apply_event(event)
        assert first.code == 200
        assert await service.apply_event(event) == first
    assert repository.hubs["HUB-LOC-1"].occupied == 0
    assert (await service.apply_event(Event(str(uuid4()), shipment, Status.PICKING, STAMP))).code == 409
    assert repository.hubs["HUB-LOC-1"].occupied == 0


async def test_event_transaction_rolls_back_status_history_place_and_deduplication(repository):
    service = DeliveryService(repository)
    shipment = await make_shipment(service)
    for status in [Status.PICKING, Status.PACKED, Status.HANDED_TO_CARRIER, Status.IN_TRANSIT,
                   Status.AT_HUB, Status.OUT_FOR_DELIVERY]:
        await service.apply_event(Event(str(uuid4()), shipment, status, STAMP))
    event = Event(str(uuid4()), shipment, Status.DELIVERED, STAMP)
    repository.fail_commit = True
    with pytest.raises(RuntimeError, match="commit"):
        await service.apply_event(event)
    assert repository.shipments[shipment].status == Status.OUT_FOR_DELIVERY
    assert repository.hubs["HUB-LOC-1"].occupied == 1
    assert event.event_id not in repository.outcomes
    assert all(e.status != Status.DELIVERED for e in repository.events[shipment])
    repository.fail_commit = False
    assert (await service.apply_event(event)).code == 200


async def test_unknown_shipment_outcome_stays_definitive_after_creation(repository):
    service = DeliveryService(repository)
    event = Event(str(uuid4()), "future-shipment", Status.PICKING, STAMP)
    first = await service.apply_event(event)
    assert first.code == 404
    shipment = await make_shipment(service)
    repository.shipments["future-shipment"] = replace(repository.shipments[shipment], id="future-shipment")
    assert await service.apply_event(event) == first
    assert repository.shipments[shipment].status == Status.CREATED


async def test_saturated_hub_reopens_below_the_reopen_ratio_only(repository):
    from market_delivery.domain.model import Hub

    service = DeliveryService(repository)
    shipment = await make_shipment(service)
    repository.hubs["HUB-LOC-1"] = Hub("HUB-LOC-1", 10, 9, "SATURATED")  # 90 % occupé, alerte reçue
    chain = [Status.PICKING, Status.PACKED, Status.HANDED_TO_CARRIER, Status.IN_TRANSIT,
             Status.AT_HUB, Status.OUT_FOR_DELIVERY, Status.DELIVERED]
    for status in chain:
        await service.apply_event(Event(str(uuid4()), shipment, status, STAMP))
    assert repository.hubs["HUB-LOC-1"].occupied == 8  # 80 % : le seuil est strict, le hub reste saturé
    assert repository.hubs["HUB-LOC-1"].status == "SATURATED"
