"""Événements de suivi ; aucune dépendance vers les services ou une base."""
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from random import Random
from uuid import UUID

STATUSES = frozenset({"CREATED", "PICKING", "PACKED", "HANDED_TO_CARRIER", "IN_TRANSIT", "AT_HUB",
                      "OUT_FOR_DELIVERY", "DELIVERED", "FAILED_ATTEMPT", "RETURNED"})
LIFECYCLE = ("PICKING", "PACKED", "HANDED_TO_CARRIER", "IN_TRANSIT", "AT_HUB", "OUT_FOR_DELIVERY", "DELIVERED")


def utc_now() -> datetime:
    return datetime.now(UTC)


def utc_date(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)  # Hypothèse du paquet : les dates naïves sont UTC.
    return stamp.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class Event:
    event_id: str
    shipment_id: str
    status: str
    occurred_at: datetime
    hub_id: str | None = None
    occupancy_delta: int | None = None
    source_event_id: str | None = None

    def envelope(self) -> dict[str, object]:
        return {"event_id": self.event_id, "event_type": "ShipmentStatusChanged", "schema_version": 1,
                "occurred_at": self.occurred_at.isoformat(),
                "payload": {"shipment_id": self.shipment_id, "status": self.status, "hub_id": self.hub_id,
                            "occupancy_delta": self.occupancy_delta, "source_event_id": self.source_event_id}}


@dataclass(frozen=True, slots=True)
class Source:
    event: Event
    received_at: datetime
    duplicate: bool = False
    message_id: str | None = None
    transport_delay_injected: bool = False
    arrival_sequence: int = 0


def _uuid(rng: Random) -> str:
    return str(UUID(int=rng.getrandbits(128), version=4))


def lifecycle(shipments: Sequence[str], rng: Random, *, now: Callable[[], datetime] = utc_now) -> Iterator[Source]:
    start = now().astimezone(UTC)
    for shipment in shipments:
        if not shipment.strip():
            raise ValueError("Identifiant d'expédition vide")
        for index, status in enumerate(LIFECYCLE, 1):
            event_id = _uuid(rng)
            delta = 1 if status == "AT_HUB" else -1 if status == "OUT_FOR_DELIVERY" else 0
            yield Source(Event(event_id, shipment, status, start + timedelta(microseconds=index),
                               occupancy_delta=delta), start)


def _synthetic_events(
    total: int, rng: Random, status: str, *, hub_id: str | None = None, occupancy_delta: int | None = None,
) -> Iterator[Source]:
    start = utc_now()
    for sequence in range(1, total + 1):
        event = Event(_uuid(rng), _uuid(rng), status, start, hub_id, occupancy_delta)
        yield Source(event, start, arrival_sequence=sequence)


def hub_burst(hub_id: str, occupancy: Decimal, capacity: int, rng: Random) -> Iterator[Source]:
    # Arrondi supérieur exact, même si le contexte Decimal ne suffit pas pour le produit.
    numerator, denominator = occupancy.as_integer_ratio()
    entries = -(-(numerator * capacity) // denominator)
    return _synthetic_events(entries, rng, "AT_HUB", hub_id=hub_id, occupancy_delta=1)


def count(total: int, rng: Random) -> Iterator[Source]:
    return _synthetic_events(total, rng, "IN_TRANSIT")
