import json
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from typing import cast
from uuid import UUID, uuid4

from market_delivery.application.ports import Transaction
from market_delivery.domain.model import (
    TERMINAL,
    Event,
    Hub,
    InconsistentOccupancy,
    Line,
    Outcome,
    Promise,
    PromiseReason,
    Shipment,
    ShipmentActivity,
    Status,
)
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

AUTO_ASSIGN = """UPDATE delivery.hub_occupancy AS o
SET occupied = o.occupied + 1, updated_at = now()
WHERE o.hub_id = (
    SELECT h.hub_id FROM delivery.hubs AS h
    JOIN delivery.hub_occupancy AS candidate ON candidate.hub_id = h.hub_id
    WHERE h.kind = 'LOCAL' AND h.assignable
        AND candidate.status = 'OPEN' AND candidate.occupied < candidate.capacity
    ORDER BY h.hub_id FOR UPDATE OF candidate LIMIT 1
) AND o.status = 'OPEN' AND o.occupied < o.capacity
RETURNING o.hub_id"""

PREFERRED_ASSIGN = """WITH preferred AS (
    SELECT hub_id FROM delivery.hubs WHERE hub_id = :hub
), candidates AS (
    SELECT hub_id, 0 AS priority FROM preferred
    UNION ALL
    SELECT links.neighbour_hub_id, 1 FROM delivery.hub_links AS links
    JOIN preferred ON preferred.hub_id = links.hub_id
), taken AS (
    UPDATE delivery.hub_occupancy AS o
    SET occupied = o.occupied + 1, updated_at = now()
    WHERE o.hub_id = (
        SELECT candidate.hub_id FROM candidates
        JOIN delivery.hub_occupancy AS candidate USING (hub_id)
        WHERE candidate.status = 'OPEN' AND candidate.occupied < candidate.capacity
        ORDER BY candidates.priority, candidate.hub_id
        LIMIT 1 FOR UPDATE OF candidate
    ) AND o.status = 'OPEN' AND o.occupied < o.capacity
    RETURNING o.hub_id, o.occupied, o.capacity, o.status
), manual AS (
    INSERT INTO delivery.hub_manual_places (id, hub_id)
    SELECT :place_id, hub_id FROM taken
    RETURNING hub_id
)
SELECT EXISTS (SELECT 1 FROM preferred) AS known, assigned.*
FROM (SELECT 1) AS result
LEFT JOIN (SELECT taken.* FROM taken JOIN manual USING (hub_id)) AS assigned ON true"""


def shipment_row(row: RowMapping) -> Shipment:
    return Shipment(row["id"], row["order_id"], row["customer_id"], row["seller_id"], Status(row["status"]),
                    row["hub_id"], row["created_at"], row["updated_at"], row["request_fingerprint"])


def hub_row(row: RowMapping | None) -> Hub | None:
    return None if row is None else Hub(row["hub_id"], row["capacity"], row["occupied"], row["status"])


# Hypothèse : réouverture sous 80 % d'occupation (saturation à 90 %) ; réglable par HUB_REOPEN_RATIO.
DEFAULT_REOPEN_RATIO = 0.80


class PostgresTransaction:
    def __init__(self, connection: AsyncConnection, reopen_ratio: float = DEFAULT_REOPEN_RATIO) -> None:
        self.connection = connection
        self.reopen_ratio = reopen_ratio

    async def lock_order(self, order_id: str) -> None:
        await self.connection.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                                      {"key": "delivery-order:" + order_id})

    async def lock_event(self, event_id: str) -> None:
        await self.connection.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                                      {"key": "delivery-event:" + event_id})

    async def shipment_statuses(self, order_ids: list[str]) -> dict[str, set[Status]]:
        result = await self.connection.execute(text("""
            SELECT DISTINCT order_id, status FROM delivery.shipments
            WHERE order_id = ANY(CAST(:order_ids AS text[])) ORDER BY order_id
            """), {"order_ids": order_ids})
        statuses: dict[str, set[Status]] = defaultdict(set)
        for row in result.mappings():
            statuses[row["order_id"]].add(Status(row["status"]))
        return statuses

    async def order_shipments(self, order_id: str) -> list[Shipment]:
        result = await self.connection.execute(text(
            "SELECT * FROM delivery.shipments WHERE order_id = :order_id ORDER BY seller_id"), {"order_id": order_id})
        return [shipment_row(row) for row in result.mappings()]

    async def delayed_shipments(self, cutoff: datetime, *, limit: int) -> list[ShipmentActivity]:
        result = await self.connection.execute(text("""
            SELECT s.id, s.hub_id, s.status, COALESCE(latest.occurred_at, s.created_at) AS last_event_at
            FROM delivery.shipments AS s
            LEFT JOIN LATERAL (
                SELECT occurred_at FROM delivery.shipment_events
                WHERE shipment_id = s.id ORDER BY occurred_at DESC, application_order DESC LIMIT 1
            ) AS latest ON true
            WHERE s.status <> ALL(CAST(:terminal AS text[]))
              AND COALESCE(latest.occurred_at, s.created_at) <= :cutoff
            ORDER BY last_event_at, s.id
            LIMIT :limit
            """), {"terminal": [status.value for status in TERMINAL], "cutoff": cutoff, "limit": limit})
        return [ShipmentActivity(row["id"], row["hub_id"], Status(row["status"]), row["last_event_at"])
                for row in result.mappings()]

    async def shipment(self, shipment_id: str, *, lock: bool = False) -> Shipment | None:
        query = "SELECT * FROM delivery.shipments WHERE id = :id"
        if lock:
            query += " FOR UPDATE"
        row = (await self.connection.execute(text(query), {"id": shipment_id})).mappings().first()
        return None if row is None else shipment_row(row)

    async def automatic_hub(self) -> str | None:
        return cast(str | None, (await self.connection.execute(text(AUTO_ASSIGN))).scalar_one_or_none())

    async def list_hubs(self) -> list[Hub]:
        result = await self.connection.execute(text(
            "SELECT hub_id, capacity, occupied, status FROM delivery.hub_occupancy ORDER BY hub_id"))
        return [Hub(row["hub_id"], row["capacity"], row["occupied"], row["status"]) for row in result.mappings()]

    async def hub(self, hub_id: str) -> Hub | None:
        row = (await self.connection.execute(text(
            "SELECT hub_id, capacity, occupied, status FROM delivery.hub_occupancy WHERE hub_id = :hub"),
            {"hub": hub_id})).mappings().first()
        return hub_row(row)

    async def take_place(self, hub_id: str) -> Hub | None:
        row = (await self.connection.execute(text("""UPDATE delivery.hub_occupancy
            SET occupied = occupied + 1, updated_at = now()
            WHERE hub_id = :hub AND status = 'OPEN' AND occupied < capacity
            RETURNING hub_id, occupied, capacity, status"""),
            {"hub": hub_id})).mappings().first()
        return hub_row(row)

    async def take_preferred_place(self, hub_id: str) -> tuple[bool, Hub | None]:
        row = (await self.connection.execute(text(PREFERRED_ASSIGN),
                                             {"hub": hub_id, "place_id": uuid4()})).mappings().one()
        return bool(row["known"]), hub_row(row) if row["hub_id"] is not None else None

    async def mark_saturated(self, event_id: UUID, hub_id: str) -> bool:
        result = await self.connection.execute(text("""WITH recorded AS (
            INSERT INTO delivery.processed_alerts (event_id, hub_id) VALUES (:event_id, :hub)
            ON CONFLICT (event_id) DO NOTHING RETURNING hub_id
        ), saturated AS (
            UPDATE delivery.hub_occupancy AS o
            SET status = 'SATURATED', updated_at = now()
            FROM recorded WHERE o.hub_id = recorded.hub_id AND o.status <> 'SATURATED'
        )
        SELECT EXISTS (SELECT 1 FROM delivery.hubs WHERE hub_id = :hub)"""),
            {"event_id": event_id, "hub": hub_id})
        return bool(result.scalar_one())

    async def alert_recorded(self, event_id: UUID, hub_id: str) -> bool:
        result = await self.connection.execute(text("""SELECT EXISTS (
            SELECT 1 FROM delivery.processed_alerts WHERE event_id = :event_id AND hub_id = :hub
        )"""), {"event_id": event_id, "hub": hub_id})
        return bool(result.scalar_one())

    async def revise_hub_promises(self, event_id: UUID, hub_id: str) -> None:
        await self.connection.execute(text("SET LOCAL lock_timeout = '2s'"))
        await self.connection.execute(text("""WITH locked_shipments AS MATERIALIZED (
            SELECT id FROM delivery.shipments
            WHERE hub_id = :hub AND status NOT IN ('DELIVERED', 'RETURNED')
            ORDER BY id FOR KEY SHARE
        )
        INSERT INTO delivery.promises
            (shipment_id, version, promised_from, promised_to, basis_n, reason, source_event_id, made_at)
        SELECT shipment.id, latest.version + 1, latest.promised_from, latest.promised_to,
               latest.basis_n, 'HUB_SATURATED', CAST(:event_id AS uuid), now()
        FROM locked_shipments AS shipment
        JOIN LATERAL (
            SELECT version, promised_from, promised_to, basis_n, reason
            FROM delivery.promises
            WHERE shipment_id = shipment.id
            ORDER BY version DESC LIMIT 1
        ) AS latest ON true
        WHERE latest.reason <> 'HUB_SATURATED'
        ORDER BY shipment.id
        ON CONFLICT DO NOTHING"""), {"event_id": event_id, "hub": hub_id})

    async def release_place(self, hub_id: str) -> None:
        result = await self.connection.execute(text("""UPDATE delivery.hub_occupancy
            SET occupied = occupied - 1, updated_at = now()
            WHERE hub_id = :hub AND occupied > 0 RETURNING hub_id"""), {"hub": hub_id})
        if result.scalar_one_or_none() is None:
            raise InconsistentOccupancy("Occupation incohérente à la libération ; transaction annulée")
        # Hystérésis : un hub saturé rouvre seulement sous le seuil de réouverture, pas dès la première libération.
        await self.connection.execute(text("""UPDATE delivery.hub_occupancy
            SET status = 'OPEN', updated_at = now()
            WHERE hub_id = :hub AND status = 'SATURATED' AND occupied < capacity * CAST(:ratio AS numeric)"""),
            {"hub": hub_id, "ratio": Decimal(str(self.reopen_ratio))})

    async def manual_place(self, hub_id: str) -> None:
        await self.connection.execute(text("INSERT INTO delivery.hub_manual_places (id, hub_id) VALUES (:id, :hub)"),
                                      {"id": uuid4(), "hub": hub_id})

    async def attach(self, shipment_id: str, hub_id: str) -> None:
        await self.connection.execute(text("UPDATE delivery.shipments SET hub_id = :hub, updated_at = now() "
                                           "WHERE id = :id"), {"hub": hub_id, "id": shipment_id})

    async def insert_shipment(self, shipment: Shipment, lines: tuple[Line, ...]) -> None:
        await self.connection.execute(text("""INSERT INTO delivery.shipments
            (id, order_id, customer_id, seller_id, status, hub_id, created_at, updated_at, request_fingerprint)
            VALUES (:id, :order, :customer, :seller, :status, :hub, :created, :updated, :fingerprint)"""),
            {"id": shipment.id, "order": shipment.order_id, "customer": shipment.customer_id,
             "seller": shipment.seller_id, "status": shipment.status.value, "hub": shipment.hub_id,
             "created": shipment.created_at, "updated": shipment.updated_at,
             "fingerprint": shipment.request_fingerprint})
        await self.connection.execute(text("""INSERT INTO delivery.shipment_items (shipment_id, sku, quantity)
            VALUES (:shipment, :sku, :quantity)"""),
            [{"shipment": shipment.id, "sku": line.sku, "quantity": line.quantity} for line in lines])

    async def insert_promise(self, shipment_id: str, promise: Promise) -> None:
        await self.connection.execute(text("""INSERT INTO delivery.promises
            (shipment_id, version, promised_from, promised_to, basis_n, reason, source_event_id, made_at)
            VALUES (:shipment_id, :version, :promised_from, :promised_to, :basis_n, :reason,
                    :source_event_id, :made_at)"""),
            {"shipment_id": shipment_id, "version": promise.version, "promised_from": promise.promised_from,
             "promised_to": promise.promised_to, "basis_n": promise.basis_n, "reason": promise.reason.value,
             "source_event_id": promise.source_event_id, "made_at": promise.made_at})

    async def promises(self, shipment_id: str) -> list[Promise]:
        result = await self.connection.execute(text("""SELECT version, promised_from, promised_to, basis_n,
            reason, source_event_id, made_at FROM delivery.promises
            WHERE shipment_id = :shipment_id ORDER BY version"""), {"shipment_id": shipment_id})
        return [
            Promise(
                version=row["version"],
                promised_from=row["promised_from"],
                promised_to=row["promised_to"],
                basis_n=row["basis_n"],
                reason=PromiseReason(row["reason"]),
                source_event_id=row["source_event_id"],
                made_at=row["made_at"],
            )
            for row in result.mappings()
        ]

    async def set_status(self, event: Event) -> None:
        await self.connection.execute(text("UPDATE delivery.shipments SET status = :status, updated_at = now() "
                                           "WHERE id = :id"), {"status": event.status.value, "id": event.shipment_id})

    async def history(self, shipment_id: str) -> list[dict[str, object]]:
        result = await self.connection.execute(text("""SELECT status, occurred_at FROM delivery.shipment_events
            WHERE shipment_id = :id ORDER BY occurred_at, application_order"""), {"id": shipment_id})
        return [{"status": row["status"], "occurred_at": row["occurred_at"].isoformat()} for row in result.mappings()]

    async def append_history(self, event: Event) -> None:
        await self.connection.execute(text("""INSERT INTO delivery.shipment_events
            (event_id, shipment_id, status, occurred_at, hub_id, occupancy_delta, source_event_id)
            VALUES (CAST(:event AS uuid), :shipment, :status, :occurred, :hub, :delta, :source)"""),
            {"event": event.event_id, "shipment": event.shipment_id, "status": event.status.value,
             "occurred": event.occurred_at, "hub": event.hub_id,
             "delta": event.occupancy_delta, "source": event.source_event_id})

    async def processed(self, event: Event) -> Outcome | None:
        row = (await self.connection.execute(text(
            "SELECT * FROM delivery.processed_events WHERE event_id = CAST(:id AS uuid)"),
            {"id": event.event_id})).mappings().first()
        if row is None:
            return None
        if row["response_code"] is not None:
            return Outcome(row["response_code"], cast(dict[str, object], row["response_body"]))
        # Les imports historiques n'ont pas de réponse API enregistrée : relire l'événement d'origine.
        if row["outcome"] == "APPLIED":
            original = (await self.connection.execute(text("""SELECT shipment_id, status FROM delivery.shipment_events
                WHERE event_id = CAST(:id AS uuid) ORDER BY application_order LIMIT 1"""),
                {"id": event.event_id})).mappings().one()
            return Outcome(200, {"id": original["shipment_id"], "status": original["status"]})
        code = 404 if row["outcome"] == "UNKNOWN_SHIPMENT" else 409
        return Outcome(code, {"detail": "Expédition inconnue" if code == 404 else "Transition interdite"})

    async def record_outcome(self, event: Event, outcome: Outcome) -> None:
        label = {200: "APPLIED", 409: "REJECTED", 404: "UNKNOWN_SHIPMENT"}[outcome.code]
        await self.connection.execute(text("""INSERT INTO delivery.processed_events
            (event_id, shipment_id, outcome, response_code, response_body)
            VALUES (CAST(:id AS uuid), :shipment, :outcome, :code, CAST(:body AS jsonb))"""),
            {"id": event.event_id, "shipment": event.shipment_id, "outcome": label,
             "code": outcome.code, "body": json.dumps(outcome.body)})


class PostgresDelivery:
    def __init__(self, engine: AsyncEngine, reopen_ratio: float = DEFAULT_REOPEN_RATIO) -> None:
        self.engine = engine
        self.reopen_ratio = reopen_ratio

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[Transaction]:
        async with self.engine.begin() as connection:
            yield PostgresTransaction(connection, self.reopen_ratio)

    async def ready(self) -> bool:
        async with self.engine.connect() as connection:
            return bool((await connection.execute(text("SELECT 1"))).scalar_one() == 1)

    async def seed(self) -> None:
        hubs = [(f"HUB-REG-{i}", "REGIONAL", 1000, True) for i in (1, 2)]
        hubs += [(f"HUB-LOC-{i}", "LOCAL", 300, True) for i in range(1, 5)]
        hubs.append(("HUB-TEST-10", "LOCAL", 10, False))
        async with self.engine.begin() as connection:
            for hub_id, kind, _, assignable in hubs:
                await connection.execute(text("""INSERT INTO delivery.hubs (hub_id, name, kind, assignable)
                    VALUES (:id, :id, :kind, :assignable) ON CONFLICT (hub_id) DO UPDATE
                    SET name = excluded.name, kind = excluded.kind, assignable = excluded.assignable"""),
                    {"id": hub_id, "kind": kind, "assignable": assignable})
            await connection.execute(text("DELETE FROM delivery.hub_manual_places WHERE hub_id = 'HUB-TEST-10'"))
            await connection.execute(text("UPDATE delivery.shipments SET hub_id = NULL, updated_at = now() "
                                          "WHERE hub_id = 'HUB-TEST-10'"))
            for hub_id, _, capacity, _ in hubs:
                await connection.execute(text("""INSERT INTO delivery.hub_occupancy (hub_id, capacity, occupied, status)
                    VALUES (:id, :capacity,
                        (SELECT count(*) FROM delivery.shipments WHERE hub_id = :id
                         AND status NOT IN ('DELIVERED', 'RETURNED')) +
                        (SELECT count(*) FROM delivery.hub_manual_places WHERE hub_id = :id), 'OPEN')
                    ON CONFLICT (hub_id) DO UPDATE SET capacity = excluded.capacity, occupied = excluded.occupied,
                        status = 'OPEN', updated_at = now()"""), {"id": hub_id, "capacity": capacity})
            links = [
                {"hub": f"HUB-LOC-{i}", "neighbour": neighbour}
                for i in range(1, 5)
                for neighbour in (f"HUB-REG-{1 if i <= 2 else 2}", f"HUB-LOC-{i % 4 + 1}")
            ]
            links.extend({"hub": "HUB-TEST-10", "neighbour": neighbour} for neighbour in ("HUB-LOC-1", "HUB-REG-1"))
            await connection.execute(text("""INSERT INTO delivery.hub_links (hub_id, neighbour_hub_id)
                VALUES (:hub, :neighbour) ON CONFLICT DO NOTHING"""), links)
