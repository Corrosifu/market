import hashlib
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from market_common.roles import CUSTOMERS, INTERNAL_READERS, has_role
from market_delivery.application.ports import Repository
from market_delivery.config import (
    DEFAULT_PROMISE_BASIS_LABEL,
    DEFAULT_PROMISE_BASIS_N,
    DEFAULT_PROMISE_P50_HOURS,
    DEFAULT_PROMISE_P90_HOURS,
    DEFAULT_SHIPMENT_DELAY_MINUTES,
)
from market_delivery.domain.model import (
    TERMINAL,
    Event,
    InvalidTransition,
    Line,
    Outcome,
    Promise,
    PromiseReason,
    Shipment,
    Status,
    order_shipment_state,
    transition,
)

logger = logging.getLogger(__name__)
MAX_DELAY_ROWS = 100


class Conflict(ValueError):
    pass


class NotFound(LookupError):
    pass


def can_read(shipment: Shipment, user_id: str, role: str) -> bool:
    return has_role(role, INTERNAL_READERS) or (has_role(role, CUSTOMERS) and shipment.customer_id == user_id)


class DeliveryService:
    def __init__(
        self,
        repository: Repository,
        *,
        shipment_delay_minutes: int = DEFAULT_SHIPMENT_DELAY_MINUTES,
        promise_p50_hours: int = DEFAULT_PROMISE_P50_HOURS,
        promise_p90_hours: int = DEFAULT_PROMISE_P90_HOURS,
        promise_basis_n: int = DEFAULT_PROMISE_BASIS_N,
        promise_basis_label: str = DEFAULT_PROMISE_BASIS_LABEL,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.repository = repository
        self.shipment_delay_minutes = shipment_delay_minutes
        self.promise_p50_hours = promise_p50_hours
        self.promise_p90_hours = promise_p90_hours
        self.promise_basis_n = promise_basis_n
        self.promise_basis_label = promise_basis_label
        self.clock = clock

    async def apply_alert(self, event_id: UUID, hub_id: str) -> None:
        async with self.repository.transaction() as tx:
            known = await tx.mark_saturated(event_id, hub_id)
        if not known:
            logger.warning("alerte de saturation pour un hub inconnu")
            return
        # La saturation doit être validée avant toute attente sur les expéditions.
        async with self.repository.transaction() as tx:
            if await tx.alert_recorded(event_id, hub_id):
                await tx.revise_hub_promises(event_id, hub_id)

    async def create(self, order_id: str, customer_id: str, lines: tuple[Line, ...]) -> list[dict[str, object]]:
        canonical = sorted((line.seller_id, line.sku, line.quantity) for line in lines)
        fingerprint = hashlib.sha256(json.dumps([customer_id, canonical], ensure_ascii=False).encode()).hexdigest()
        async with self.repository.transaction() as tx:
            await tx.lock_order(order_id)
            existing = await tx.order_shipments(order_id)
            if existing:
                if any(s.request_fingerprint != fingerprint for s in existing):
                    raise Conflict("Lignes ou client différents pour cette commande ; requêtes différentes")
                return [s.summary() for s in existing]
            results = []
            for seller in sorted({line.seller_id for line in lines}):
                now = datetime.now(UTC)
                shipment = Shipment(str(uuid4()), order_id, customer_id, seller, Status.CREATED,
                                    await tx.automatic_hub(), now, now, fingerprint)
                await tx.insert_shipment(shipment, tuple(line for line in lines if line.seller_id == seller))
                await tx.append_history(Event(str(uuid4()), shipment.id, Status.CREATED, now, shipment.hub_id))
                await tx.insert_promise(shipment.id, Promise(
                    version=1,
                    promised_from=shipment.created_at + timedelta(hours=self.promise_p50_hours),
                    promised_to=shipment.created_at + timedelta(hours=self.promise_p90_hours),
                    basis_n=self.promise_basis_n,
                    reason=PromiseReason.INITIAL,
                    source_event_id=None,
                    made_at=shipment.created_at,
                ))
                results.append(shipment.summary())
            return results

    async def list_shipments(self, order_id: str, user_id: str, role: str) -> list[dict[str, object]]:
        async with self.repository.transaction() as tx:
            rows = [s.summary() for s in await tx.order_shipments(order_id)
                    if can_read(s, user_id, role)]
            if not rows:
                raise NotFound("Expéditions inconnues")
            return rows

    async def detail(self, shipment_id: str, user_id: str, role: str) -> dict[str, object]:
        async with self.repository.transaction() as tx:
            shipment = await tx.shipment(shipment_id)
            if shipment is None or not can_read(shipment, user_id, role):
                raise NotFound("Expédition inconnue")
            return shipment.summary() | {
                "history": await tx.history(shipment_id),
                "promises": await tx.promises(shipment_id),
                "basis_label": self.promise_basis_label,
            }

    async def states_by_order(self, order_ids: list[str]) -> list[dict[str, object]]:
        async with self.repository.transaction() as tx:
            statuses = await tx.shipment_statuses(order_ids)
        return [{"order_id": order_id, "state": order_shipment_state(group)} for order_id, group in statuses.items()]

    async def delays(self, threshold_minutes: int | None = None) -> dict[str, object]:
        threshold = self.shipment_delay_minutes if threshold_minutes is None else threshold_minutes
        now = self.clock()
        minute = timedelta(minutes=1)
        if threshold > (now - datetime.min.replace(tzinfo=UTC)) // minute:
            return {"items": [], "threshold_minutes": threshold}
        async with self.repository.transaction() as tx:
            delayed = await tx.delayed_shipments(now - threshold * minute, limit=MAX_DELAY_ROWS)
        return {
            "items": [
                {"shipment_id": row.shipment_id, "hub_id": row.hub_id, "status": row.status,
                 "last_event_at": row.last_event_at, "delay_minutes": (now - row.last_event_at) // minute}
                for row in delayed
            ],
            "threshold_minutes": threshold,
        }

    async def apply_event(self, event: Event) -> Outcome:
        async with self.repository.transaction() as tx:
            await tx.lock_event(event.event_id)
            replay = await tx.processed(event)
            if replay is not None:
                return replay
            shipment = await tx.shipment(event.shipment_id, lock=True)
            if shipment is None:
                outcome = Outcome(404, {"detail": "Expédition inconnue"})
            else:
                try:
                    transition(shipment.status, event.status)
                except InvalidTransition as error:
                    outcome = Outcome(409, {"detail": str(error)})
                else:
                    await tx.set_status(event)
                    await tx.append_history(event)
                    if event.status in TERMINAL and shipment.hub_id is not None:
                        await tx.release_place(shipment.hub_id)
                    outcome = Outcome(200, {"id": shipment.id, "status": event.status.value})
            await tx.record_outcome(event, outcome)
            return outcome

    async def list_hubs(self) -> list[dict[str, object]]:
        async with self.repository.transaction() as tx:
            hubs = await tx.list_hubs()
        return [{"hub_id": hub.hub_id, "capacity": hub.capacity, "held": hub.occupied, "status": hub.status}
                for hub in hubs]

    async def hub(self, hub_id: str) -> dict[str, object]:
        async with self.repository.transaction() as tx:
            hub = await tx.hub(hub_id)
            if hub is None:
                raise NotFound("Hub inconnu")
            return {"hub_id": hub.hub_id, "occupied": hub.occupied, "capacity": hub.capacity, "status": hub.status}

    async def assign(self, hub_id: str, shipment_id: str | None = None) -> dict[str, object]:
        async with self.repository.transaction() as tx:
            if shipment_id is not None:
                shipment = await tx.shipment(shipment_id, lock=True)
                if shipment is None:
                    raise NotFound("Expédition inconnue")
                if shipment.status in TERMINAL or shipment.hub_id is not None:
                    raise Conflict("Expédition terminale ou déjà affectée")
            taken = await tx.take_place(hub_id)
            if taken is None:
                if await tx.hub(hub_id) is None:
                    raise NotFound("Hub inconnu")
                raise Conflict("Hub plein ou saturé")
            if shipment_id is None:
                await tx.manual_place(hub_id)
            else:
                await tx.attach(shipment_id, hub_id)
            return {"hub_id": hub_id, "occupied": taken.occupied, "capacity": taken.capacity}

    async def assign_preferred(self, preferred_hub: str) -> dict[str, object]:
        async with self.repository.transaction() as tx:
            known, taken = await tx.take_preferred_place(preferred_hub)
            if not known:
                raise NotFound("Hub inconnu")
            if taken is None:
                raise Conflict("Aucune place disponible dans le hub préféré ou ses voisins")
            return {"hub_id": taken.hub_id, "occupied": taken.occupied, "capacity": taken.capacity}
