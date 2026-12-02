from dataclasses import replace

import pytest
from market_delivery.application.service import Conflict, DeliveryService, NotFound
from market_delivery.domain.model import Line

pytestmark = pytest.mark.anyio


async def test_assignment_attaches_unassigned_shipment_and_records_manual_places(repository):
    service = DeliveryService(repository)
    repository.hubs["HUB-LOC-1"] = replace(repository.hubs["HUB-LOC-1"], occupied=300)
    shipment = (await service.create("order-a", "customer-a", (Line("sku", 1, "seller"),)))[0]
    assert shipment["hub_id"] is None  # Pas de refus de création si tous les hubs automatiques sont pleins.
    assert (await service.assign("HUB-TEST-10"))["occupied"] == 1
    assert (await service.assign("HUB-TEST-10", shipment["id"]))["occupied"] == 2
    assert repository.shipments[shipment["id"]].hub_id == "HUB-TEST-10"
    assert repository.manual == ["HUB-TEST-10"]
    with pytest.raises(Conflict):
        await service.assign("HUB-TEST-10", shipment["id"])
    assert repository.hubs["HUB-TEST-10"].occupied == 2


async def test_assignment_refuses_full_or_unknown_hub_without_losing_places(repository):
    service = DeliveryService(repository)
    for _ in range(10):
        await service.assign("HUB-TEST-10")
    with pytest.raises(Conflict, match="plein"):
        await service.assign("HUB-TEST-10")
    with pytest.raises(NotFound):
        await service.assign("unknown")
    assert repository.hubs["HUB-TEST-10"].occupied == 10 and len(repository.manual) == 10


async def test_failed_assignment_commit_rolls_back_manual_place_and_occupancy(repository):
    service = DeliveryService(repository)
    repository.fail_commit = True
    with pytest.raises(RuntimeError):
        await service.assign("HUB-TEST-10")
    assert repository.hubs["HUB-TEST-10"].occupied == 0 and not repository.manual
