import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from market_delivery.domain.model import TERMINAL, Hub, InconsistentOccupancy, PromiseReason, ShipmentActivity


@pytest.fixture
def anyio_backend():
    return "asyncio"


class MemoryRepository:
    """Double transactionnel ; la course SQL réelle est vérifiée sur PostgreSQL."""
    def __init__(self):
        self.shipments = {}
        self.events = {}
        self.shipment_promises = defaultdict(list)
        self.outcomes = {}
        self.hubs = {"HUB-LOC-1": Hub("HUB-LOC-1", 300, 0), "HUB-TEST-10": Hub("HUB-TEST-10", 10, 0)}
        self.links = {}
        self.processed_alerts = {}
        self.saturation_updates = []
        self.manual = []
        self.commits = 0
        self.fail_commit = False
        self.lock = asyncio.Lock()

    @asynccontextmanager
    async def transaction(self):
        async with self.lock:
            snapshot = deepcopy((self.shipments, self.events, self.outcomes, self.hubs, self.manual,
                                 self.processed_alerts, self.saturation_updates, self.shipment_promises))
            try:
                yield self
                if self.fail_commit:
                    raise RuntimeError("commit interrompu")
                self.commits += 1
            except BaseException:
                (self.shipments, self.events, self.outcomes, self.hubs, self.manual,
                 self.processed_alerts, self.saturation_updates, self.shipment_promises) = snapshot
                raise

    async def ready(self):
        return True

    async def lock_order(self, order_id):
        pass

    async def lock_event(self, event_id):
        pass

    async def shipment_statuses(self, order_ids):
        result = defaultdict(set)
        for shipment in self.shipments.values():
            if shipment.order_id in order_ids:
                result[shipment.order_id].add(shipment.status)
        return result

    async def order_shipments(self, order_id):
        return sorted((s for s in self.shipments.values() if s.order_id == order_id), key=lambda s: s.seller_id)

    async def delayed_shipments(self, cutoff, *, limit):
        rows = []
        for shipment in self.shipments.values():
            events = self.events.get(shipment.id, [])
            last_event_at = max((event.occurred_at for event in events), default=shipment.created_at)
            if shipment.status not in TERMINAL and last_event_at <= cutoff:
                rows.append(ShipmentActivity(shipment.id, shipment.hub_id, shipment.status, last_event_at))
        return sorted(rows, key=lambda row: (row.last_event_at, row.shipment_id))[:limit]

    async def shipment(self, shipment_id, *, lock=False):
        return self.shipments.get(shipment_id)

    async def automatic_hub(self):
        if await self.take_place("HUB-LOC-1"):
            return "HUB-LOC-1"
        return None

    async def list_hubs(self):
        return [self.hubs[key] for key in sorted(self.hubs)]

    async def hub(self, hub_id):
        return self.hubs.get(hub_id)

    async def take_place(self, hub_id):
        hub = self.hubs.get(hub_id)
        if hub and hub.status == "OPEN" and hub.occupied < hub.capacity:
            self.hubs[hub_id] = replace(hub, occupied=hub.occupied + 1)
            return self.hubs[hub_id]
        return None

    async def take_preferred_place(self, hub_id):
        if hub_id not in self.hubs:
            return False, None
        for candidate in [hub_id, *sorted(self.links.get(hub_id, []))]:
            hub = await self.take_place(candidate)
            if hub is not None:
                await self.manual_place(hub.hub_id)
                return True, hub
        return True, None

    async def mark_saturated(self, event_id, hub_id):
        key = str(event_id)
        known = hub_id in self.hubs
        if key in self.processed_alerts:
            return known
        self.processed_alerts[key] = hub_id
        if known and self.hubs[hub_id].status != "SATURATED":
            self.hubs[hub_id] = replace(self.hubs[hub_id], status="SATURATED")
            self.saturation_updates.append(hub_id)
        return known

    async def alert_recorded(self, event_id, hub_id):
        return self.processed_alerts.get(str(event_id)) == hub_id

    async def revise_hub_promises(self, event_id, hub_id):
        for shipment in self.shipments.values():
            if shipment.hub_id != hub_id or shipment.status in TERMINAL:
                continue
            promises = await self.promises(shipment.id)
            if not promises or promises[-1].reason == PromiseReason.HUB_SATURATED:
                continue
            latest = promises[-1]
            await self.insert_promise(shipment.id, replace(
                latest, version=latest.version + 1, reason=PromiseReason.HUB_SATURATED,
                source_event_id=event_id, made_at=datetime.now(UTC),
            ))

    async def release_place(self, hub_id):
        hub = self.hubs[hub_id]
        if hub.occupied < 1:
            raise InconsistentOccupancy("occupation incohérente")
        occupied = hub.occupied - 1
        status = "OPEN" if hub.status == "SATURATED" and occupied < hub.capacity * 0.80 else hub.status
        self.hubs[hub_id] = replace(hub, occupied=occupied, status=status)

    async def manual_place(self, hub_id):
        self.manual.append(hub_id)

    async def attach(self, shipment_id, hub_id):
        self.shipments[shipment_id] = replace(self.shipments[shipment_id], hub_id=hub_id)

    async def insert_shipment(self, shipment, lines):
        self.shipments[shipment.id] = shipment

    async def insert_promise(self, shipment_id, promise):
        self.shipment_promises[shipment_id].append(promise)

    async def promises(self, shipment_id):
        return sorted(self.shipment_promises.get(shipment_id, []), key=lambda promise: promise.version)

    async def set_status(self, event):
        self.shipments[event.shipment_id] = replace(self.shipments[event.shipment_id], status=event.status)

    async def history(self, shipment_id):
        rows = self.events.get(shipment_id, [])
        return [{"status": e.status.value, "occurred_at": e.occurred_at.isoformat()}
                for e in sorted(rows, key=lambda e: e.occurred_at)]

    async def append_history(self, event):
        self.events.setdefault(event.shipment_id, []).append(event)

    async def processed(self, event):
        return self.outcomes.get(event.event_id)

    async def record_outcome(self, event, outcome):
        self.outcomes[event.event_id] = outcome


@pytest.fixture
def repository():
    return MemoryRepository()
