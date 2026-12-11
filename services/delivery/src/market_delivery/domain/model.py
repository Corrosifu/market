from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class Status(StrEnum):
    CREATED = "CREATED"
    PICKING = "PICKING"
    PACKED = "PACKED"
    HANDED_TO_CARRIER = "HANDED_TO_CARRIER"
    IN_TRANSIT = "IN_TRANSIT"
    AT_HUB = "AT_HUB"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    FAILED_ATTEMPT = "FAILED_ATTEMPT"
    RETURNED = "RETURNED"


class OrderShipmentState(StrEnum):
    PREPARING = "PREPARING"
    IN_TRANSIT = "IN_TRANSIT"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"


TRANSIT_STATUSES = frozenset({Status.HANDED_TO_CARRIER, Status.IN_TRANSIT, Status.AT_HUB, Status.OUT_FOR_DELIVERY})
FAILED_STATUSES = frozenset({Status.FAILED_ATTEMPT, Status.RETURNED})


def order_shipment_state(statuses: set[Status]) -> OrderShipmentState:
    if statuses & FAILED_STATUSES:
        return OrderShipmentState.FAILED
    if statuses == {Status.DELIVERED}:
        return OrderShipmentState.DELIVERED
    if statuses & TRANSIT_STATUSES:
        return OrderShipmentState.IN_TRANSIT
    return OrderShipmentState.PREPARING


TERMINAL = frozenset({Status.DELIVERED, Status.RETURNED})
TRANSITIONS = {
    Status.CREATED: {Status.PICKING}, Status.PICKING: {Status.PACKED},
    Status.PACKED: {Status.HANDED_TO_CARRIER}, Status.HANDED_TO_CARRIER: {Status.IN_TRANSIT},
    Status.IN_TRANSIT: {Status.AT_HUB}, Status.AT_HUB: {Status.OUT_FOR_DELIVERY},
    Status.OUT_FOR_DELIVERY: {Status.DELIVERED, Status.FAILED_ATTEMPT, Status.RETURNED},
    Status.FAILED_ATTEMPT: {Status.AT_HUB},
}


class InconsistentOccupancy(RuntimeError):
    """Une place à libérer n'existe pas dans le compteur persistant."""


class InvalidTransition(Exception):
    pass


def transition(current: Status, target: Status) -> Status:
    if target not in TRANSITIONS.get(current, set()):
        raise InvalidTransition(f"Transition interdite : {current} → {target}")
    return target


@dataclass(frozen=True)
class Line:
    sku: str
    quantity: int
    seller_id: str


@dataclass(frozen=True)
class Shipment:
    id: str
    order_id: str
    customer_id: str
    seller_id: str
    status: Status
    hub_id: str | None
    created_at: datetime
    updated_at: datetime
    request_fingerprint: str | None = None

    def summary(self) -> dict[str, object]:
        return {"id": self.id, "order_id": self.order_id, "seller_id": self.seller_id,
                "status": self.status.value, "hub_id": self.hub_id}


class PromiseReason(StrEnum):
    INITIAL = "INITIAL"
    HUB_SATURATED = "HUB_SATURATED"


@dataclass(frozen=True)
class Promise:
    version: int
    promised_from: datetime
    promised_to: datetime
    basis_n: int
    reason: PromiseReason
    source_event_id: UUID | None
    made_at: datetime


@dataclass(frozen=True)
class ShipmentActivity:
    shipment_id: str
    hub_id: str | None
    status: Status
    last_event_at: datetime


@dataclass(frozen=True)
class Event:
    event_id: str
    shipment_id: str
    status: Status
    occurred_at: datetime
    hub_id: str | None = None
    occupancy_delta: int | None = None
    source_event_id: str | None = None


@dataclass(frozen=True)
class Hub:
    hub_id: str
    capacity: int
    occupied: int
    status: str = "OPEN"


@dataclass(frozen=True)
class Outcome:
    code: int
    body: dict[str, object]
