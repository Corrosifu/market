"""Réservations transactionnelles avec mise à jour conditionnelle côté PostgreSQL."""

from collections.abc import Sequence
from uuid import NAMESPACE_URL, uuid4, uuid5

from market_inventory.domain.model import (
    InsufficientStock,
    InvalidReservation,
    Line,
    Reservation,
    ReservationConflict,
    ReservedLine,
    Status,
    Stock,
    UnknownReservation,
    normalize_lines,
)
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

SEED_LOCK_SHARED = text("SELECT pg_advisory_xact_lock_shared(hashtextextended('inventory:seed', 0))")

RESERVE = text("""
UPDATE inventory.stock SET available = available - :q, reserved = reserved + :q, updated_at = now()
WHERE sku = :sku AND available >= :q
RETURNING product_id, seller_id, hub_id
""")
CONFIRM = text("""UPDATE inventory.stock SET reserved = reserved - :q, updated_at = now()
WHERE sku = :sku AND reserved >= :q RETURNING sku""")
RELEASE = text("""UPDATE inventory.stock SET reserved = reserved - :q, updated_at = now(), available = available + :q
WHERE sku = :sku AND reserved >= :q RETURNING sku""")
ROWS = text("""SELECT sku, quantity, status, product_id, seller_id, hub_id
FROM inventory.stock_reservations WHERE order_id = :order_id ORDER BY sku""")
MOVEMENT = text("""INSERT INTO inventory.inventory_movements
(movement_id, sku, product_id, seller_id, hub_id, movement_type, quantity_delta, occurred_at)
VALUES (:movement_id, :sku, :product_id, :seller_id, :hub_id, :movement_type, :delta, now())""")


def reservation(order_id: str, rows: Sequence[RowMapping]) -> Reservation:
    states = {Status(row["status"]) for row in rows}
    if len(states) != 1:
        raise ReservationConflict("États de réservation incohérents")
    return Reservation(
        order_id, states.pop(),
        tuple(ReservedLine(str(row["sku"]), int(row["quantity"]), row["seller_id"]) for row in rows),
    )


def stock_row(row: RowMapping) -> Stock:
    return Stock(str(row["sku"]), int(row["available"]), int(row["reserved"]))


class PostgresInventory:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def _lock(self, connection: AsyncConnection, order_id: str) -> None:
        # Le seed exclusif attend la fin des mutations ; les commandes restent concurrentes entre elles.
        await connection.execute(SEED_LOCK_SHARED)
        await connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": "inventory:order:" + order_id}
        )

    async def reserve(self, order_id: str, lines: tuple[Line, ...]) -> Reservation:
        if not order_id:
            raise InvalidReservation("Identifiant de commande requis")
        lines = normalize_lines(lines)
        async with self.engine.begin() as connection:
            await self._lock(connection, order_id)
            rows = (await connection.execute(ROWS, {"order_id": order_id})).mappings().all()
            if rows:
                existing = reservation(order_id, rows)
                if tuple(Line(item.sku, item.quantity) for item in existing.lines) != lines:
                    raise ReservationConflict("Commande déjà réservée avec des lignes différentes")
                return existing
            reserved: list[ReservedLine] = []
            for line in lines:
                metadata = (await connection.execute(RESERVE, {"sku": line.sku, "q": line.quantity})).mappings().first()
                if metadata is None:
                    raise InsufficientStock(f"Stock insuffisant : {line.sku}")
                reserved.append(ReservedLine(line.sku, line.quantity, metadata["seller_id"]))
                values = dict(metadata, reservation_id=str(uuid4()), order_id=order_id, sku=line.sku, q=line.quantity)
                await connection.execute(
                    text("""INSERT INTO inventory.stock_reservations
                    (reservation_id, order_id, sku, product_id, seller_id, hub_id, quantity, status, created_at)
                    VALUES (:reservation_id, :order_id, :sku, :product_id, :seller_id, :hub_id,
                            :q, 'RESERVED', now())"""),
                    values,
                )
                await connection.execute(
                    MOVEMENT, dict(values, movement_id=str(uuid4()), movement_type="RESERVE", delta=-line.quantity)
                )
        return Reservation(order_id, Status.RESERVED, tuple(reserved))

    async def finish(self, order_id: str, status: Status) -> None:
        if status not in {Status.CONFIRMED, Status.RELEASED}:
            raise InvalidReservation("Transition terminale requise")
        async with self.engine.begin() as connection:
            await self._lock(connection, order_id)
            rows = (await connection.execute(ROWS, {"order_id": order_id})).mappings().all()
            if not rows:
                if status == Status.RELEASED:
                    return
                raise UnknownReservation(order_id)
            current = reservation(order_id, rows)
            if current.status == status:
                return
            if current.status != Status.RESERVED:
                raise ReservationConflict("Une réservation terminale ne peut pas être inversée")
            update = RELEASE if status == Status.RELEASED else CONFIRM
            for row in rows:
                values = dict(row, q=row["quantity"])
                changed = (await connection.execute(update, values)).mappings().first()
                if changed is None:
                    raise ReservationConflict("Compteur réservé incohérent")
                await connection.execute(
                    MOVEMENT,
                    dict(
                        values,
                        movement_id=str(uuid4()),
                        movement_type="RELEASE" if status == Status.RELEASED else "CONFIRM",
                        delta=int(row["quantity"]) if status == Status.RELEASED else -int(row["quantity"]),
                    ),
                )
            await connection.execute(
                text("UPDATE inventory.stock_reservations SET status = :status WHERE order_id = :order_id"),
                {"status": status.value, "order_id": order_id},
            )

    async def delete_stock(self, sku: str) -> bool:
        params = {"sku": sku}
        async with self.engine.begin() as connection:
            await connection.execute(SEED_LOCK_SHARED)
            # La réservation modifie la même ligne avant d'insérer son historique.
            stock = await connection.execute(
                text("SELECT sku FROM inventory.stock WHERE sku = :sku FOR UPDATE"), params,
            )
            if stock.scalar_one_or_none() is None:
                return False
            used = await connection.execute(text("""
                SELECT EXISTS (SELECT 1 FROM inventory.stock_reservations WHERE sku = :sku)
                """), params)
            if used.scalar_one():
                raise ReservationConflict("Stock déjà réservé")
            await connection.execute(text("DELETE FROM inventory.inventory_movements WHERE sku = :sku"), params)
            await connection.execute(text("DELETE FROM inventory.stock WHERE sku = :sku"), params)
        return True

    async def set_stock(self, sku: str, available: int, seller_id: str | None) -> Stock:
        query = text("""
            INSERT INTO inventory.stock AS stock (sku, available, reserved, seller_id, on_hand)
            VALUES (:sku, :available, 0, :seller_id, :available)
            ON CONFLICT (sku) DO UPDATE SET
                available = EXCLUDED.available,
                seller_id = COALESCE(stock.seller_id, EXCLUDED.seller_id),
                updated_at = CASE
                    WHEN stock.available <> EXCLUDED.available
                         OR (stock.seller_id IS NULL AND EXCLUDED.seller_id IS NOT NULL)
                    THEN now() ELSE stock.updated_at
                END
            RETURNING sku, available, reserved
            """)
        async with self.engine.begin() as connection:
            await connection.execute(SEED_LOCK_SHARED)
            result = await connection.execute(query, {"sku": sku, "available": available, "seller_id": seller_id})
            return stock_row(result.mappings().one())

    async def list_stock(self, limit: int, offset: int, skus: list[str] | None) -> tuple[list[Stock], int]:
        query = text("""
            WITH matches AS NOT MATERIALIZED (
                SELECT sku, available, reserved FROM inventory.stock
                WHERE CAST(:skus AS text[]) IS NULL OR sku = ANY(CAST(:skus AS text[]))
            )
            SELECT page.*, totals.total
            FROM (SELECT count(*) AS total FROM matches) AS totals
            LEFT JOIN (
                SELECT sku, available, reserved FROM matches ORDER BY sku LIMIT :limit OFFSET :offset
            ) AS page ON true
            ORDER BY page.sku
            """)
        async with self.engine.connect() as connection:
            result = await connection.execute(query, {"skus": skus, "limit": limit, "offset": offset})
            rows = result.mappings().all()
        return [stock_row(row) for row in rows if row["sku"] is not None], int(rows[0]["total"])

    async def stock(self, sku: str) -> Stock | None:
        async with self.engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        text("SELECT sku, available, reserved FROM inventory.stock WHERE sku = :sku"), {"sku": sku}
                    )
                )
                .mappings()
                .first()
            )
        return None if row is None else stock_row(row)

    async def ready(self) -> bool:
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1 FROM inventory.stock LIMIT 1"))
        return True

    async def seed(self) -> None:
        async with self.engine.begin() as connection:
            await connection.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('inventory:seed', 0))"))
            demo_seller = str(uuid5(NAMESPACE_URL, "market:seller@market.test"))
            fixtures = (
                ("SKU-DEMO-1", 100, demo_seller), ("SKU-DEMO-2", 100, demo_seller),
                ("SKU-LAST-1", 1, demo_seller), ("SKU-SELLER-A-1", 100, "SELLER-TEST-A"),
                ("SKU-SELLER-B-1", 100, "SELLER-TEST-B"),
            )
            # Mêmes SKU que les fixtures du catalogue, sans dépendance entre les services.
            catalog_fixtures = (
                ("SKU-F17E00000001", 36), ("SKU-F17E00000002", 24), ("SKU-F17E00000003", 18),
                ("SKU-F17E00000004", 3), ("SKU-F17E00000005", 42), ("SKU-F17E00000006", 0),
                ("SKU-F17E00000007", 30), ("SKU-F17E00000008", 21), ("SKU-F17E00000009", 48),
                ("SKU-F17E0000000A", 2), ("SKU-F17E0000000B", 27), ("SKU-F17E0000000C", 15),
            )
            catalog_stock = tuple((sku, available, demo_seller) for sku, available in catalog_fixtures)
            for sku, available, seller_id in fixtures + catalog_stock:
                await connection.execute(
                    text("DELETE FROM inventory.stock_reservations WHERE sku = :sku"), {"sku": sku}
                )
                await connection.execute(
                    text("""INSERT INTO inventory.stock (sku, available, reserved, on_hand, seller_id, updated_at)
                    VALUES (:sku, :available, 0, :available, :seller, now()) ON CONFLICT (sku) DO UPDATE
                    SET available = EXCLUDED.available, reserved = 0,
                        on_hand = EXCLUDED.on_hand, seller_id = EXCLUDED.seller_id, updated_at = now()"""),
                    {"sku": sku, "available": available, "seller": seller_id},
                )
