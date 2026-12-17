import json
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from market_common.roles import Role
from market_order.adapters.dependencies import Dependency
from market_order.adapters.gateways import HttpCatalog, HttpInventory, HttpPayment
from market_order.adapters.postgres import PostgresOrders
from market_order.application.saga import OrderService
from market_order.config import Settings, SummarySettings
from market_order.main import create_app
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


@pytest.fixture(scope="module")
def database_url():
    """Base jetable : MARKET_ORDER_TEST_DB_URL si fournie, sinon un PostgreSQL démarré par testcontainers."""
    url = os.getenv("MARKET_ORDER_TEST_DB_URL")
    if url:
        yield url
        return
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("postgres:16.8-alpine", driver="asyncpg") as container:
        yield container.get_connection_url()


@pytest.fixture
async def postgres(database_url):
    engine = create_async_engine(database_url, hide_parameters=True)

    def migrate(connection):
        scripts = ScriptDirectory(str(Path(__file__).resolve().parents[2] / "alembic"))
        with Operations.context(MigrationContext.configure(connection)):
            for revision in reversed(list(scripts.walk_revisions())):
                revision.module.upgrade()

    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE SCHEMA orders"))
            await conn.run_sync(migrate)
        try:
            yield engine
        finally:
            async with engine.begin() as conn:
                await conn.execute(text("DROP SCHEMA orders CASCADE"))
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_summary_aggregates_statuses_and_time_windows_in_postgres(postgres):
    at = datetime.now(UTC)
    events = [
        ("paid", at - timedelta(seconds=5), "CONFIRMED", 20),
        ("declined", at - timedelta(minutes=5), "CANCELLED", 100),
        ("stock", at - timedelta(minutes=10), "CANCELLED", 100),
        ("pending", at - timedelta(minutes=15), "PENDING", 100),
        ("recent", at - timedelta(hours=2), "CONFIRMED", 30),
        ("older", at - timedelta(hours=7), "CONFIRMED", 40),
        ("archived", at - timedelta(days=2), "CONFIRMED", 50),
    ]
    async with postgres.begin() as conn:
        await conn.execute(text("""INSERT INTO orders.orders (id, ordered_at, customer_id, status, total_gbp)
            VALUES (:id, :at, 'u', :status, :amount)"""), [
            {"id": order_id, "at": created_at, "status": status, "amount": amount}
            for order_id, created_at, status, amount in events
        ])
        await conn.execute(text("""INSERT INTO orders.saga_instances (order_id, ordered_at, step, owner, reason) VALUES
            ('declined', :declined, 'DONE', 'worker', 'PAYMENT_DECLINED'),
            ('stock', :stock, 'DONE', 'worker', 'STOCK_UNAVAILABLE')"""),
            {"declined": events[1][1], "stock": events[2][1]})
        await conn.execute(text("""INSERT INTO orders.order_lines (id, order_id, sku, quantity, unit_price_gbp) VALUES
            ('l1','paid','a',6,1), ('l2','recent','a',3,1), ('l3','older','a',600,1),
            ('l4','stock','a',600,1), ('l5','recent','b',3,1)"""))

    app = create_app()
    app.state.orders = PostgresOrders(postgres)
    headers = {"X-User-Id": "analyst-id", "X-User-Role": Role.ANALYST}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        path = "/v1/orders/summary"
        response = await http.get(path, headers=headers)
        assert response.status_code == 200
        summary = response.json()
        assert summary["orders_total"] == 4
        assert summary["orders_today"] == sum(
            status == "CONFIRMED" and created_at.date() == at.date() for _, created_at, status, _ in events
        )
        assert summary["revenue_gbp"] == "140.00"
        assert summary["payment_failure_rate_percent"] is None
        assert summary["units_per_hour_by_sku"] == {"a": 1.5, "b": 0.5}
        assert summary["sales_window_hours"] == 6
        hours = [(datetime.fromisoformat(row["hour"]), row["orders"]) for row in summary["hourly"]]
        assert len(hours) == 12
        assert hours[-1][0] == at.replace(minute=0, second=0, microsecond=0)
        assert all(end - start == timedelta(hours=1) for (start, _), (end, _) in pairwise(hours))
        assert sum(count for _, count in hours) == 6
        assert any(count == 0 for _, count in hours)

        async with postgres.begin() as conn:
            await conn.execute(text("""INSERT INTO orders.orders (id, ordered_at, customer_id, status, total_gbp)
                VALUES ('fifth', :at, 'u', 'PENDING', 100)"""),
                               {"at": at})
        response = await http.get(path, headers=headers)
        assert response.json()["payment_failure_rate_percent"] == 20

        app.state.orders = PostgresOrders(postgres, SummarySettings(
            order_summary_hourly_window_hours=4,
            order_summary_payment_window_hours=3,
            order_summary_payment_min_orders=6,
            order_summary_sales_window_hours=4,
        ))
        response = await http.get(path, headers=headers)
        assert response.status_code == 200
        summary = response.json()
        assert summary["sales_window_hours"] == 4
        assert summary["units_per_hour_by_sku"] == {"a": 2.25, "b": 0.75}
        assert len(summary["hourly"]) == 4
        assert sum(row["orders"] for row in summary["hourly"]) == 6
        assert summary["payment_failure_rate_percent"] == pytest.approx(100 / 6)


@pytest.mark.anyio
async def test_order_quotes_each_sku_and_replays_without_repricing(postgres):
    charges = []
    quotes = []
    catalog_online = True

    async def respond(request):
        if request.url.host == "catalog":
            quotes.append(request)
            if not catalog_online:
                raise httpx.ConnectError("catalogue inaccessible")
            return httpx.Response(200, json={"items": [
                {"sku": "a", "title": "A", "amount": "7.25", "currency": "GBP"},
                {"sku": "b", "title": "B", "amount": "2.30", "currency": "GBP"},
            ]})
        if request.url.host == "payment":
            charges.append(json.loads(request.content)["amount"])
            return httpx.Response(201, json={"status": "CAPTURED", "payment_id": "payment"})
        if request.url.path == "/v1/reservations":
            return httpx.Response(201, json={"status": "RESERVED", "lines": []})
        assert request.url.path.endswith("/confirm")
        return httpx.Response(204)

    settings = Settings.model_validate({"ORDERS_DB_PASSWORD": "test-only"})
    repository = PostgresOrders(postgres)
    app = create_app()
    app.state.orders = repository
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as dependencies:
        app.state.service = OrderService(
            repository,
            HttpInventory(Dependency("inventory", settings.inventory_url, 1, dependencies, settings)),
            HttpPayment(Dependency("payment", settings.payment_url, 1, dependencies, settings), settings.environment),
            settings.order_stub_unit_price_gbp,
            60,
            catalog=HttpCatalog(Dependency("catalog", str(settings.catalog_url), 1, dependencies, settings)),
            stub_price_allowed=settings.environment == "local",
        )
        headers = {"X-User-Id": "user", "X-User-Role": Role.CLIENT, "Idempotency-Key": "quote"}
        lines = [{"sku": "a", "quantity": 2}, {"sku": "b", "quantity": 3}, {"sku": "unknown", "quantity": 1}]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            response = await http.post("/v1/orders", json={"lines": lines}, headers=headers)
            assert response.status_code == 201
            assert response.json()["status"] == "CONFIRMED"
            catalog_online = False
            replay = await http.post("/v1/orders", json={"lines": lines}, headers=headers)
            assert replay.status_code == 201 and replay.json() == response.json()
            orders = (await http.get("/v1/orders", headers=headers)).json()
            assert orders["total"] == 1 and orders["items"][0]["total_gbp"] == "31.40"

    assert charges == ["31.40"]
    quote, = quotes
    assert quote.method == "GET" and quote.url.path == "/v1/catalog/prices"
    assert quote.url.params["skus"] == "a,b,unknown"
    assert quote.headers["X-User-Id"] == "order" and quote.headers["X-User-Role"] == Role.SERVICE_ACCOUNT
    async with postgres.connect() as conn:
        result = await conn.execute(text("SELECT sku, unit_price_gbp FROM orders.order_lines"))
        prices = {sku: price for sku, price in result}
        assert prices == {"a": Decimal("7.25"), "b": Decimal("2.30"), "unknown": Decimal("10.00")}


@pytest.mark.anyio
async def test_saga_metrics_count_persisted_transitions_once_across_recovery(postgres):
    from market_common.telemetry import get_metrics_registry
    from market_order.domain.models import Line, Reason, Reply, Saga, Step

    app = create_app()
    registry = get_metrics_registry(app)
    orders = PostgresOrders(postgres, metrics_registry=registry)
    saga = await orders.begin("customer", "key", (Line("sku", 1, unit_price_gbp=Decimal("10")),), Decimal("10"), False)
    assert isinstance(saga, Saga)
    await orders.checkpoint(saga, Step.RESERVING)
    await orders.checkpoint(saga, Step.RESERVED)
    await orders.checkpoint(saga, Step.PAYING)
    await orders.checkpoint(saga, Step.RELEASING, Reason.PAYMENT_DECLINED, 201)

    for step in (Step.RESERVING, Step.RESERVED, Step.PAYING, Step.RELEASING):
        assert registry.get_sample_value("market_saga_orders_total", {"state": step.value}) == 1
    assert registry.get_sample_value("market_saga_compensations_total", {"reason": "payment_failed"}) == 1

    restarted_app = create_app()
    restarted_registry = get_metrics_registry(restarted_app)
    restarted_orders = PostgresOrders(postgres, metrics_registry=restarted_registry)
    recovered = await restarted_orders.claim_stale(0, set())
    assert recovered is not None and recovered.step == Step.RELEASING
    await restarted_orders.checkpoint(recovered, Step.RELEASING, Reason.PAYMENT_DECLINED, 201)
    reply = Reply(201, {"id": saga.order_id, "status": "CANCELLED"})
    await restarted_orders.finish(recovered, False, Reason.PAYMENT_DECLINED, reply)
    await restarted_orders.finish(recovered, False, Reason.PAYMENT_DECLINED, reply)

    assert restarted_registry.get_sample_value("market_saga_orders_total", {"state": "RELEASING"}) in (None, 0)
    assert restarted_registry.get_sample_value("market_saga_compensations_total", {"reason": "payment_failed"}) in (
        None, 0,
    )
    assert restarted_registry.get_sample_value("market_saga_orders_total", {"state": "DONE"}) == 1


@pytest.mark.anyio
async def test_best_sellers_ranks_confirmed_units_in_a_window_anchored_on_the_last_confirmed_order(postgres):
    last = datetime(2026, 5, 20, 12, 0, tzinfo=UTC)
    orders = [
        ("last", last, "CONFIRMED"), ("early", last - timedelta(days=29), "CONFIRMED"),
        ("old", last - timedelta(days=30), "CONFIRMED"),  # borne exclue : ordered_at > ancre - 30 jours
        ("cancelled", last - timedelta(days=1), "CANCELLED"), ("pending", last - timedelta(days=1), "PENDING"),
        ("later-pending", last + timedelta(days=3), "PENDING"),  # ne déplace pas l'ancre
    ]
    lines = [
        ("last", "b", 2), ("last", "c", 2), ("early", "a", 2), ("early", "b", 1), ("early", "d", 5),
        ("old", "old-only", 50), ("cancelled", "cancelled-only", 40), ("pending", "pending-only", 40),
        ("later-pending", "pending-only", 40),
    ]
    async with postgres.begin() as conn:
        await conn.execute(text("""INSERT INTO orders.orders (id, ordered_at, customer_id, status, total_gbp)
            VALUES (:id, :at, 'secret-customer', :status, 10)"""),
                           [{"id": i, "at": at, "status": status} for i, at, status in orders])
        await conn.execute(text("""INSERT INTO orders.order_lines (id, order_id, sku, quantity, unit_price_gbp)
            VALUES (:id, :order, :sku, :q, 1)"""),
                           [{"id": f"line-{n}", "order": o, "sku": sku, "q": q} for n, (o, sku, q) in enumerate(lines)])
    repository = PostgresOrders(postgres)

    items = await repository.best_sellers(10, 30)
    assert items == [("d", 5), ("b", 3), ("a", 2), ("c", 2)]  # égalité a/c à 2 : départage par SKU
    assert all(type(units) is int for _, units in items)
    assert await repository.best_sellers(2, 30) == [("d", 5), ("b", 3)]
    assert await repository.best_sellers(10, 1) == [("b", 2), ("c", 2)]


@pytest.mark.anyio
async def test_best_sellers_is_empty_when_no_order_is_confirmed(postgres):
    async with postgres.begin() as conn:
        await conn.execute(text("""INSERT INTO orders.orders (id, ordered_at, customer_id, status, total_gbp)
            VALUES ('p', now(), 'u', 'PENDING', 10)"""))
        await conn.execute(text("""INSERT INTO orders.order_lines (id, order_id, sku, quantity, unit_price_gbp)
            VALUES ('l', 'p', 'a', 1, 1)"""))
    assert await PostgresOrders(postgres).best_sellers(10, 30) == []
