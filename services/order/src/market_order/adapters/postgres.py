"""Chaque méthode libère sa connexion avant de rendre la main au service appelant."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from itertools import groupby
from uuid import uuid4

from market_order.application.ports import Publisher
from market_order.config import SummarySettings
from market_order.domain.models import (
    BodyMismatch,
    Conflict,
    Line,
    OwnershipLost,
    Reason,
    Reply,
    Saga,
    Step,
    event,
    fingerprint,
)
from prometheus_client import CollectorRegistry, Counter
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine


def _line_view(sku: str, quantity: int, price: Decimal | None) -> dict[str, object]:
    return {"sku": sku, "quantity": quantity, "unit_price_gbp": None if price is None else format(price, ".2f")}


class PostgresOrders:
    def __init__(
        self, engine: AsyncEngine, summary_settings: SummarySettings | None = None, *,
        metrics_registry: CollectorRegistry | None = None,
    ) -> None:
        self.engine = engine
        self.summary_settings = summary_settings or SummarySettings()

        self._states = self._compensations = None
        if metrics_registry is not None:
            self._states = Counter(
                "market_saga_orders_total", "Entrées dans les étapes de la saga.",
                ("state",), registry=metrics_registry,
            )
            self._compensations = Counter(
                "market_saga_compensations_total", "Compensations déclenchées.",
                ("reason",), registry=metrics_registry,
            )

    def _record_transition(self, step: Step, reason: Reason | None = None) -> None:
        if self._states is not None:
            self._states.labels(step.value).inc()
        if step == Step.RELEASING and reason is not None and self._compensations is not None:
            label = "payment_failed" if reason == Reason.PAYMENT_DECLINED else reason.value.lower()
            self._compensations.labels(label).inc()

    async def replay(self, customer_id: str, key: str, lines: tuple[Line, ...]) -> Reply | None:
        async with self.engine.connect() as connection:
            return await self._replay(connection, customer_id, key, fingerprint(lines))

    @staticmethod
    async def _replay(connection: AsyncConnection, customer_id: str, key: str, digest: str) -> Reply | None:
        result = await connection.execute(
            text("""SELECT fingerprint, response_code, response_body
                FROM orders.idempotency_keys WHERE customer_id = :customer AND key = :key"""),
            {"customer": customer_id, "key": key},
        )
        row = result.mappings().first()
        if row is None:
            return None
        if row["fingerprint"] != digest:
            raise BodyMismatch("La clé existe avec un autre corps")
        if row["response_code"] is None:
            raise Conflict("Commande en cours")
        return Reply(int(row["response_code"]), dict(row["response_body"]))

    async def begin(
        self, customer_id: str, key: str, lines: tuple[Line, ...], total: Decimal, simulate_failure: bool
    ) -> Saga | Reply:
        saga = Saga(
            str(uuid4()), datetime.now(UTC), customer_id, lines, total, str(uuid4()), simulate_failure=simulate_failure
        )
        digest = fingerprint(lines)
        async with self.engine.begin() as connection:
            inserted = (
                (
                    await connection.execute(
                        text("""INSERT INTO orders.idempotency_keys
                (customer_id, key, fingerprint, order_id) VALUES (:customer, :key, :digest, :id)
                ON CONFLICT (customer_id, key) DO NOTHING RETURNING order_id"""),
                        {"customer": customer_id, "key": key, "digest": digest, "id": saga.order_id},
                    )
                )
                .mappings()
                .first()
            )
            if inserted is None:
                replay = await self._replay(connection, customer_id, key, digest)
                if replay is None:
                    raise Conflict("Commande en cours")
                return replay
            await connection.execute(
                text("""INSERT INTO orders.orders
                (id, ordered_at, customer_id, status, total_gbp)
                VALUES (:id, :at, :customer, 'PENDING', :total)"""),
                {"id": saga.order_id, "at": saga.ordered_at, "customer": customer_id, "total": total},
            )
            for line in lines:
                if line.unit_price_gbp is None:
                    raise ValueError("Prix unitaire requis")
                await connection.execute(
                    text("""INSERT INTO orders.order_lines
                    (id, order_id, sku, quantity, unit_price_gbp) VALUES (:id, :order, :sku, :q, :price)"""),
                    {
                        "id": str(uuid4()),
                        "order": saga.order_id,
                        "sku": line.sku,
                        "q": line.quantity,
                        "price": line.unit_price_gbp,
                    },
                )
            await connection.execute(
                text("""INSERT INTO orders.saga_instances
                (order_id, ordered_at, step, owner, simulate_failure)
                VALUES (:id, :at, 'RESERVING', :owner, :simulate)"""),
                {"id": saga.order_id, "at": saga.ordered_at, "owner": saga.owner, "simulate": simulate_failure},
            )
        self._record_transition(Step.RESERVING)
        return saga

    async def checkpoint(self, saga: Saga, step: Step, reason: Reason | None = None, code: int | None = None) -> None:
        parameters = {
            "step": step.value,
            "reason": reason.value if reason else None,
            "code": code,
            "id": saga.order_id,
            "owner": saga.owner,
        }
        async with self.engine.begin() as connection:
            transition = await connection.execute(
                text("""UPDATE orders.saga_instances
                SET step = :step, reason = :reason, response_code = :code, updated_at = clock_timestamp()
                WHERE order_id = :id AND owner = :owner AND step <> 'DONE' AND step <> :step
                RETURNING order_id"""),
                parameters,
            )
            changed = transition.mappings().first() is not None
            if not changed:
                heartbeat = await connection.execute(
                    text("""UPDATE orders.saga_instances
                    SET reason = :reason, response_code = :code, updated_at = clock_timestamp()
                    WHERE order_id = :id AND owner = :owner AND step <> 'DONE' AND step = :step
                    RETURNING order_id"""),
                    parameters,
                )
                if heartbeat.mappings().first() is None:
                    raise OwnershipLost(saga.order_id)
            if step == Step.RESERVED:
                for line in saga.lines:
                    await connection.execute(
                        text("UPDATE orders.order_lines SET seller_id = :seller WHERE order_id = :id AND sku = :sku"),
                        {"seller": line.seller_id, "id": saga.order_id, "sku": line.sku},
                    )
        # Le checkpoint peut seulement rafraîchir la date lors d'une reprise.
        if changed:
            self._record_transition(step, reason)
        saga.step, saga.reason, saga.response_code = step, reason, code

    async def remember(self, saga: Saga, reply: Reply) -> None:
        async with self.engine.begin() as connection:
            await self._remember(connection, saga, reply)

    async def _remember(self, connection: AsyncConnection, saga: Saga, reply: Reply) -> None:
        # La première réponse est immuable, y compris un 503 PENDING repris ensuite avec succès.
        await connection.execute(
            text("""UPDATE orders.idempotency_keys
            SET response_code = :code, response_body = CAST(:body AS JSONB)
            WHERE order_id = :id AND response_code IS NULL"""),
            {"id": saga.order_id, "code": reply.code, "body": json.dumps(reply.body)},
        )

    async def finish(self, saga: Saga, confirmed: bool, reason: Reason | None, reply: Reply) -> None:
        envelope = event(saga, confirmed, reason)
        async with self.engine.begin() as connection:
            owned = (
                (
                    await connection.execute(
                        text("""SELECT owner, step FROM orders.saga_instances
                WHERE order_id = :id FOR UPDATE"""),
                        {"id": saga.order_id},
                    )
                )
                .mappings()
                .first()
            )
            if owned is None or owned["owner"] != saga.owner:
                raise OwnershipLost(saga.order_id)
            if owned["step"] == "DONE":
                return
            changed = (
                (
                    await connection.execute(
                        text("""UPDATE orders.orders SET status = :status
                WHERE id = :id AND ordered_at = :at AND status = 'PENDING' RETURNING id"""),
                        {
                            "status": "CONFIRMED" if confirmed else "CANCELLED",
                            "id": saga.order_id,
                            "at": saga.ordered_at,
                        },
                    )
                )
                .mappings()
                .first()
            )
            if changed is None:
                return
            await connection.execute(
                text("""UPDATE orders.saga_instances
                SET step = 'DONE', updated_at = clock_timestamp(), reason = :reason, response_code = :code
                WHERE order_id = :id AND owner = :owner"""),
                {
                    "id": saga.order_id,
                    "owner": saga.owner,
                    "reason": reason.value if reason else None,
                    "code": reply.code,
                },
            )
            await connection.execute(
                text("""INSERT INTO orders.outbox (event_id, order_id, payload)
                VALUES (:event_id, :id, CAST(:payload AS JSONB))"""),
                {"event_id": envelope["event_id"], "id": saga.order_id, "payload": json.dumps(envelope)},
            )
            await self._remember(connection, saga, reply)
        self._record_transition(Step.DONE)
        saga.step = Step.DONE

    async def get(
        self, order_id: str, customer_scope: str | None, *, include_customer_id: bool,
    ) -> dict[str, object] | None:
        async with self.engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        text("""SELECT id, status, ordered_at, total_gbp,
                    CASE WHEN :include_customer_id THEN customer_id END AS customer_id
                FROM orders.orders
                WHERE id = :id AND (CAST(:customer AS TEXT) IS NULL OR customer_id = :customer)
                ORDER BY ordered_at DESC LIMIT 1"""),
                        {"id": order_id, "customer": customer_scope, "include_customer_id": include_customer_id},
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            lines = await self._lines(connection, order_id)
            return self._view(row, [_line_view(item.sku, item.quantity, item.unit_price_gbp) for item in lines])

    @staticmethod
    def _view(row: RowMapping, lines: list[dict[str, object]]) -> dict[str, object]:
        return {
            "id": str(row["id"]),
            "status": str(row["status"]),
            "lines": lines,
            "total_gbp": format(row["total_gbp"] or Decimal(0), ".2f"),
            "created_at": row["ordered_at"],
            "customer_id": row["customer_id"],
        }

    async def list_orders(
        self, customer_scope: str | None, limit: int, offset: int, *, include_customer_id: bool,
    ) -> dict[str, object]:
        async with self.engine.connect() as connection:
            result = await connection.execute(
                text("""WITH scoped AS (
                    SELECT id, status, ordered_at, total_gbp,
                        CASE WHEN :include_customer_id THEN customer_id END AS customer_id
                    FROM orders.orders
                    WHERE CAST(:customer AS TEXT) IS NULL OR customer_id = :customer
                ), page AS (
                    SELECT * FROM scoped ORDER BY ordered_at DESC, id DESC LIMIT :limit OFFSET :offset
                ), tally AS (
                    SELECT count(*) AS total FROM scoped
                )
                SELECT tally.total, page.*, lines.sku, lines.quantity, lines.unit_price_gbp
                FROM tally LEFT JOIN page ON TRUE
                LEFT JOIN orders.order_lines lines ON lines.order_id = page.id
                ORDER BY page.ordered_at DESC, page.id DESC, lines.id"""),
                {
                    "customer": customer_scope,
                    "include_customer_id": include_customer_id,
                    "limit": limit,
                    "offset": offset,
                },
            )
            rows = result.mappings().all()

        items = []
        for (order_id, _), group in groupby(rows, key=lambda row: (row["id"], row["ordered_at"])):
            if order_id is None:
                continue
            order_rows = list(group)
            lines = [
                _line_view(row["sku"], row["quantity"], row["unit_price_gbp"])
                for row in order_rows if row["sku"] is not None
            ]
            items.append(self._view(order_rows[0], lines))
        return {"items": items, "total": rows[0]["total"]}

    async def summary(self) -> dict[str, object]:
        settings = self.summary_settings
        async with self.engine.connect() as connection:
            result = await connection.execute(
                text("""WITH bounds AS (
                    SELECT now() AS at, date_trunc('hour', now(), 'UTC') AS hour,
                           date_trunc('day', now(), 'UTC') AS day,
                           date_trunc('hour', now(), 'UTC')
                               - (CAST(:hourly_window_hours AS integer) - 1) * interval '1 hour' AS first_hour
                ), totals AS (
                    SELECT count(*) AS orders_total,
                           count(*) FILTER (WHERE o.ordered_at >= b.day AND o.ordered_at <= b.at) AS orders_today,
                           coalesce(sum(o.total_gbp), 0.00) AS revenue_gbp
                    FROM orders.orders o CROSS JOIN bounds b
                    WHERE o.status = 'CONFIRMED'
                ), counts_by_hour AS (
                    SELECT date_trunc('hour', o.ordered_at, 'UTC') AS hour, count(*) AS orders
                    FROM orders.orders o CROSS JOIN bounds b
                    WHERE o.ordered_at BETWEEN b.first_hour AND b.at
                    GROUP BY 1
                ), hourly AS (
                    SELECT jsonb_agg(jsonb_build_object('hour', bucket.hour, 'orders', coalesce(c.orders, 0))
                                     ORDER BY bucket.hour) AS hourly
                    FROM bounds b
                    CROSS JOIN LATERAL generate_series(b.first_hour, b.hour, interval '1 hour')
                        AS bucket(hour)
                    LEFT JOIN counts_by_hour c ON c.hour = bucket.hour
                ), payment_failures AS (
                    SELECT CASE WHEN count(*) >= CAST(:payment_min_orders AS integer)
                                THEN 100.0 * count(*) FILTER (WHERE s.reason = :declined) / count(*)
                           END AS payment_failure_rate_percent
                    FROM orders.orders o CROSS JOIN bounds b
                    LEFT JOIN orders.saga_instances s ON s.order_id = o.id AND s.ordered_at = o.ordered_at
                    WHERE o.ordered_at BETWEEN b.at - CAST(:payment_window_hours AS integer) * interval '1 hour'
                                           AND b.at
                ), sku_rates AS (
                    SELECT l.sku, CAST(sum(l.quantity) AS numeric) / CAST(:sales_window_hours AS integer)
                           AS units_per_hour
                    FROM orders.orders o CROSS JOIN bounds b
                    JOIN orders.order_lines l ON l.order_id = o.id
                    WHERE o.status = 'CONFIRMED'
                      AND o.ordered_at BETWEEN b.at - CAST(:sales_window_hours AS integer) * interval '1 hour'
                                           AND b.at
                    GROUP BY l.sku
                )
                SELECT totals.*, hourly.*, payment_failures.*,
                       coalesce((SELECT jsonb_object_agg(sku, units_per_hour) FROM sku_rates), '{}')
                            AS units_per_hour_by_sku
                FROM totals CROSS JOIN hourly CROSS JOIN payment_failures"""),
                {
                    "declined": Reason.PAYMENT_DECLINED.value,
                    "hourly_window_hours": settings.order_summary_hourly_window_hours,
                    "payment_window_hours": settings.order_summary_payment_window_hours,
                    "payment_min_orders": settings.order_summary_payment_min_orders,
                    "sales_window_hours": settings.order_summary_sales_window_hours,
                },
            )
            row = dict(result.mappings().one())
        row["revenue_gbp"] = format(row["revenue_gbp"], ".2f")
        row["sales_window_hours"] = settings.order_summary_sales_window_hours
        return row

    async def best_sellers(self, limit: int, days: int) -> list[tuple[str, int]]:
        """Unités confirmées par SKU. La fenêtre se termine à la dernière commande confirmée (pas à « maintenant ») :
        un jeu synthétique ancien reste classable. La date d'ancrage reste interne, jamais renvoyée.
        Lecture seule : ni client ni vendeur n'est sélectionné."""
        async with self.engine.connect() as connection:
            result = await connection.execute(
                text("""WITH anchor AS (
                    SELECT max(ordered_at) AS at FROM orders.orders WHERE status = 'CONFIRMED'
                ), ranked AS (
                    SELECT l.sku, CAST(sum(l.quantity) AS bigint) AS units
                    FROM orders.orders o CROSS JOIN anchor a
                    JOIN orders.order_lines l ON l.order_id = o.id
                    WHERE o.status = 'CONFIRMED'
                      AND o.ordered_at > a.at - make_interval(days => CAST(:days AS integer))
                      AND o.ordered_at <= a.at
                    GROUP BY l.sku
                    ORDER BY units DESC, l.sku ASC
                    LIMIT CAST(:limit AS integer)
                )
                SELECT sku, units FROM ranked ORDER BY units DESC, sku ASC"""),
                {"limit": limit, "days": days},
            )
            rows = result.mappings().all()
        return [(str(row["sku"]), int(row["units"])) for row in rows]

    async def _lines(self, connection: AsyncConnection, order_id: str) -> tuple[Line, ...]:
        rows = (
            (
                await connection.execute(
                    text("""SELECT sku, quantity, seller_id, unit_price_gbp FROM orders.order_lines
            WHERE order_id = :id ORDER BY id"""),
                    {"id": order_id},
                )
            )
            .mappings()
            .all()
        )
        return tuple(
            Line(str(row["sku"]), int(row["quantity"]),
                 str(row["seller_id"]) if row["seller_id"] is not None else None, row["unit_price_gbp"])
            for row in rows
        )

    async def claim_stale(self, seconds: float, active: set[str]) -> Saga | None:
        async with self.engine.begin() as connection:
            row = (
                (
                    await connection.execute(
                        text("""SELECT order_id FROM orders.saga_instances
                WHERE step <> 'DONE' AND updated_at < clock_timestamp() - :seconds * interval '1 second'
                AND NOT (order_id = ANY(CAST(:active AS TEXT[])))
                ORDER BY updated_at LIMIT 1 FOR UPDATE SKIP LOCKED"""),
                        {"seconds": seconds, "active": list(active)},
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            owner = str(uuid4())
            await connection.execute(
                text("""UPDATE orders.saga_instances SET owner = :owner,
                updated_at = clock_timestamp() WHERE order_id = :id"""),
                {"owner": owner, "id": row["order_id"]},
            )
            saga_row = (
                (
                    await connection.execute(
                        text("""SELECT o.id, o.ordered_at, o.customer_id,
                o.total_gbp, s.step, s.owner, s.simulate_failure, s.reason, s.response_code
                FROM orders.orders o JOIN orders.saga_instances s
                ON o.id = s.order_id AND o.ordered_at = s.ordered_at WHERE s.order_id = :id"""),
                        {"id": row["order_id"]},
                    )
                )
                .mappings()
                .one()
            )
            return await self._saga(connection, saga_row)

    async def _saga(self, connection: AsyncConnection, row: RowMapping) -> Saga:
        return Saga(
            str(row["id"]),
            row["ordered_at"],
            str(row["customer_id"]),
            await self._lines(connection, str(row["id"])),
            Decimal(row["total_gbp"]),
            str(row["owner"]),
            Step(row["step"]),
            bool(row["simulate_failure"]),
            Reason(row["reason"]) if row["reason"] else None,
            int(row["response_code"]) if row["response_code"] is not None else None,
        )

    async def relay_once(self, publisher: Publisher) -> bool:
        async with self.engine.begin() as connection:
            row = (
                (
                    await connection.execute(
                        text("""SELECT event_id, order_id, payload FROM orders.outbox
                WHERE published_at IS NULL ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED""")
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                return False
            await publisher.send(str(row["order_id"]), dict(row["payload"]))
            await connection.execute(
                text("""UPDATE orders.outbox SET published_at = clock_timestamp()
                WHERE event_id = :id"""),
                {"id": row["event_id"]},
            )
        return True

    async def ready(self) -> bool:
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1 FROM orders.saga_instances LIMIT 1"))
        return True
