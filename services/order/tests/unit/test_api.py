import sqlite3
from contextlib import asynccontextmanager
from decimal import Decimal
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from market_common.roles import Role
from market_order.adapters.postgres import PostgresOrders
from market_order.application.saga import OrderService
from market_order.config import Settings
from market_order.domain.models import BodyMismatch, Line, Reply
from market_order.main import create_app


class Rows:
    def __init__(self, cursor):
        self.rows = [dict(row) for row in cursor.fetchall()]

    def mappings(self):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def one(self):
        assert len(self.rows) == 1
        return self.rows[0]

    def all(self):
        return self.rows


class Database:
    """Exécute les requêtes de lecture réelles : ni prédicat d'accès ni idempotence simulés."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            ATTACH ':memory:' AS orders;
            CREATE TABLE orders.orders (id TEXT, ordered_at TEXT, customer_id TEXT, status TEXT, total_gbp NUMERIC);
            INSERT INTO orders.orders VALUES ('ORD_SOURCE','2026-01-01T00:00:00Z','customer-source','CONFIRMED',20);
            CREATE TABLE orders.order_lines (
                id TEXT, order_id TEXT, sku TEXT, quantity INTEGER, seller_id TEXT, unit_price_gbp NUMERIC
            );
            INSERT INTO orders.order_lines VALUES ('line', 'ORD_SOURCE', 'sku', 2, NULL, NULL);
            CREATE TABLE orders.idempotency_keys (customer_id TEXT, key TEXT, fingerprint TEXT,
                order_id TEXT, response_code INTEGER, response_body TEXT, PRIMARY KEY (customer_id, key));
        """)

    @asynccontextmanager
    async def connect(self):
        yield self

    @asynccontextmanager
    async def begin(self):
        try:
            yield self
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    async def execute(self, statement, params=None):
        return Rows(self.db.execute(str(statement), params or {}))


@pytest.mark.anyio
async def test_get_order_of_another_customer_returns_404():
    app = create_app()
    app.state.orders = PostgresOrders(Database())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        path = "/v1/orders/ORD_SOURCE"
        assert (await http.get(path)).status_code == 401
        assert (await http.get(path, headers={"X-User-Id": "other", "X-User-Role": Role.CUSTOMER})).status_code == 404
        owner = await http.get(path, headers={"X-User-Id": "customer-source", "X-User-Role": Role.CUSTOMER})
        assert owner.status_code == 200
        assert owner.json() == {
            "id": "ORD_SOURCE", "status": "CONFIRMED",
            "lines": [{"sku": "sku", "quantity": 2, "unit_price_gbp": None, "title": None}],
            "total_gbp": "20.00", "created_at": "2026-01-01T00:00:00Z",
        }
        forbidden = await http.get(path, headers={"X-User-Id": "customer-source", "X-User-Role": Role.CATALOG_MANAGER})
        assert forbidden.status_code == 403
        assert (await http.get(path, headers={"X-User-Id": "other", "X-User-Role": Role.OPS})).status_code == 200
        owner_headers = {"X-User-Id": "customer-source", "X-User-Role": Role.CUSTOMER}
        assert (await http.get("/v1/orders/missing", headers=owner_headers)).status_code == 404
    # Aucune table saga n'existe : la lecture du paquet doit fonctionner sans elle.


@pytest.mark.anyio
async def test_same_idempotency_key_with_different_body_is_rejected():
    database = Database()
    database.db.execute("INSERT INTO orders.idempotency_keys VALUES ('client','key','other','order',NULL,NULL)")
    database.db.commit()
    with pytest.raises(BodyMismatch):
        await PostgresOrders(database).begin("client", "key", (Line("sku", 1),), Decimal("10.00"), False)


@pytest.mark.anyio
async def test_missing_key_is_400_and_missing_identity_is_401():
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        body = {"lines": [{"sku": "sku", "quantity": 1}]}
        headers = {"X-User-Id": "client", "X-User-Role": Role.CLIENT}
        assert (await http.post("/v1/orders", json=body)).status_code == 401
        assert (await http.post("/v1/orders", json=body, headers=headers)).status_code == 400


@pytest.mark.anyio
@pytest.mark.parametrize(
    "lines",
    [
        [],
        [{"sku": "sku", "quantity": 0}],
        [{"sku": "sku", "quantity": True}],
        [{"sku": "sku", "quantity": -1}],
        [{"sku": "sku", "quantity": 1.5}],
    ],
)
async def test_invalid_lines_are_rejected_before_database_access(lines):
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        headers = {"X-User-Id": "client", "X-User-Role": Role.CLIENT, "Idempotency-Key": "key"}
        result = await http.post("/v1/orders", json={"lines": lines}, headers=headers)
    assert result.status_code == 422


@pytest.mark.anyio
async def test_order_request_rejects_oversized_lines_and_skus_before_starting_order():
    app = create_app()
    service = AsyncMock(spec=OrderService)
    service.create.return_value = Reply(201, {"id": "order", "status": "CONFIRMED"})
    app.state.service = service
    headers = {"X-User-Id": "client", "X-User-Role": Role.CUSTOMER, "Idempotency-Key": "key"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        for lines, location in (
            ([{"sku": "sku", "quantity": 1}] * 51, ["body", "lines"]),
            ([{"sku": "a" * 65, "quantity": 1}], ["body", "lines", 0, "sku"]),
        ):
            result = await http.post("/v1/orders", json={"lines": lines}, headers=headers)
            assert result.status_code == 422
            assert result.json()["detail"][0]["loc"] == location
    service.create.assert_not_called()


def test_openapi_export_matches_versioned_contract_without_external_services(monkeypatch, tmp_path):
    import json
    from pathlib import Path

    from market_order.main import app
    from market_order.openapi import export

    monkeypatch.delenv("ORDERS_DB_PASSWORD", raising=False)
    contract = Path(__file__).resolve().parents[4] / "contracts/openapi/order.json"
    committed = contract.read_bytes()
    destination = tmp_path / "order.json"
    export(destination)
    generated = destination.read_bytes()
    assert generated == committed
    assert b"\r" not in generated
    assert app.openapi() == json.loads(committed)


@pytest.mark.anyio
async def test_matching_inflight_key_returns_conflict_from_persisted_row():
    from market_order.domain.models import Conflict, fingerprint

    database = Database()
    lines = (Line("sku", 1),)
    database.db.execute(
        "INSERT INTO orders.idempotency_keys VALUES (?,?,?,?,NULL,NULL)", ("client", "key", fingerprint(lines), "order")
    )
    database.db.commit()
    with pytest.raises(Conflict):
        await PostgresOrders(database).begin("client", "key", lines, Decimal("10.00"), False)


@pytest.mark.anyio
async def test_reserved_checkpoint_saves_sellers_with_ownership():
    from dataclasses import replace
    from datetime import UTC, datetime

    from market_order.domain.models import OwnershipLost, Saga, Step

    database = Database()
    database.db.create_function("clock_timestamp", 0, lambda: "2026-05-01T00:00:00Z")
    database.db.executescript("""
        CREATE TABLE orders.saga_instances (order_id TEXT PRIMARY KEY, owner TEXT, step TEXT,
            reason TEXT, response_code INTEGER, updated_at TEXT);
        INSERT INTO orders.saga_instances (order_id, owner, step) VALUES ('ORD_SOURCE', 'owner', 'RESERVING');
    """)
    repository = PostgresOrders(database)
    saga = Saga("ORD_SOURCE", datetime(2026, 1, 1, tzinfo=UTC), "customer-source",
                (Line("sku", 2, "seller-reserved"),), Decimal("20.00"), "owner")
    await repository.checkpoint(saga, Step.RESERVED)
    assert database.db.execute("SELECT seller_id FROM orders.order_lines").fetchone()[0] == "seller-reserved"
    assert database.db.execute("SELECT step FROM orders.saga_instances").fetchone()[0] == "RESERVED"
    other = replace(saga, owner="other", lines=(Line("sku", 2, "seller-other"),))
    with pytest.raises(OwnershipLost):
        await repository.checkpoint(other, Step.RESERVED)
    assert database.db.execute("SELECT seller_id FROM orders.order_lines").fetchone()[0] == "seller-reserved"


@pytest.mark.anyio
@pytest.mark.parametrize("role", [None, Role.CATALOG_MANAGER, Role.ANALYST, Role.OPS])
async def test_order_creation_checks_role_before_validating_lines(role):
    app = create_app()
    headers = {"X-User-Id": "user"}
    if role is not None:
        headers["X-User-Role"] = role
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        result = await http.post("/v1/orders", json={"lines": []}, headers=headers)
    assert result.status_code == 403


@pytest.mark.anyio
async def test_order_creation_checks_identity_and_role_even_for_malformed_json():
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        for identity, expected in (
            ({}, 401),
            ({"X-User-Id": "manager", "X-User-Role": Role.CATALOG_MANAGER}, 403),
            ({"X-User-Id": "customer", "X-User-Role": Role.CUSTOMER}, 422),
        ):
            response = await http.post(
                "/v1/orders", content=b'{"lines":', headers={"Content-Type": "application/json", **identity}
            )
            assert response.status_code == expected


@pytest.mark.anyio
async def test_order_list_applies_scope_before_pagination_and_count():
    app = create_app()
    database = Database()
    database.db.executescript("""
        INSERT INTO orders.orders VALUES
            ('new-other', '2026-01-03T00:00:00Z', 'other', 'PENDING', 10),
            ('new-own', '2026-01-02T00:00:00Z', 'customer-source', 'PENDING', 10);
    """)
    app.state.orders = PostgresOrders(database)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        path = "/v1/orders"
        customer = {"X-User-Id": "customer-source", "X-User-Role": Role.CLIENT}
        analyst = {"X-User-Id": "analyst-id", "X-User-Role": Role.ANALYST}
        own = await http.get(path, headers=customer)
        assert [item["id"] for item in own.json()["items"]] == ["new-own", "ORD_SOURCE"]
        assert own.json()["total"] == 2
        page = await http.get(path, params={"limit": 1, "offset": 1}, headers=analyst)
        assert [item["id"] for item in page.json()["items"]] == ["new-own"]
        assert page.json()["total"] == 3
        empty = await http.get(path, params={"offset": 2}, headers=customer)
        assert empty.json() == {"items": [], "total": 2}


@pytest.mark.anyio
async def test_order_reads_expose_stored_unit_price_and_null_legacy_price():
    app = create_app()
    database = Database()
    database.db.executescript("""
        INSERT INTO orders.order_lines VALUES ('new-line', 'ORD_SOURCE', 'priced', 1, NULL, 7.5);
    """)
    app.state.orders = PostgresOrders(database)
    headers = {"X-User-Id": "customer-source", "X-User-Role": Role.CUSTOMER}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        detail = await http.get("/v1/orders/ORD_SOURCE", headers=headers)
        page = await http.get("/v1/orders", headers=headers)

    assert detail.status_code == page.status_code == 200
    expected = [
        {"sku": "sku", "quantity": 2, "unit_price_gbp": None, "title": None},
        {"sku": "priced", "quantity": 1, "unit_price_gbp": "7.50", "title": None},
    ]
    assert detail.json()["lines"] == page.json()["items"][0]["lines"] == expected


@pytest.mark.anyio
@pytest.mark.parametrize("role", [Role.CUSTOMER, Role.CLIENT])
async def test_customers_never_receive_customer_id(role):
    app = create_app()
    app.state.orders = PostgresOrders(Database())
    headers = {"X-User-Id": "customer-source", "X-User-Role": role}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        detail = await http.get("/v1/orders/ORD_SOURCE", headers=headers)
        page = await http.get("/v1/orders", headers=headers)

    assert detail.status_code == page.status_code == 200
    assert page.json()["total"] == 1
    assert page.json()["items"] == [detail.json()]
    assert "customer_id" not in detail.json()


@pytest.mark.anyio
@pytest.mark.parametrize("role", [Role.SERVICE_ACCOUNT, Role.ADMIN, Role.ANALYST])
async def test_service_account_receives_customer_id(role):
    app = create_app()
    app.state.orders = PostgresOrders(Database())
    headers = {"X-User-Id": "reader", "X-User-Role": role}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        detail = await http.get("/v1/orders/ORD_SOURCE", headers=headers)
        page = await http.get("/v1/orders", headers=headers)

    assert detail.status_code == page.status_code == 200
    assert page.json()["items"] == [detail.json()]
    if role == Role.SERVICE_ACCOUNT:
        assert detail.json()["customer_id"] == "customer-source"
    else:
        assert "customer_id" not in detail.json()


@pytest.mark.anyio
async def test_order_list_rejects_missing_rights_and_out_of_range_pagination():
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        path = "/v1/orders"
        manager = {"X-User-Id": "manager-id", "X-User-Role": Role.CATALOG_MANAGER}
        customer = {"X-User-Id": "customer-source", "X-User-Role": Role.CUSTOMER}
        assert (await http.get(path)).status_code == 401
        assert (await http.get(path, headers=manager)).status_code == 403
        for params in ({"limit": 0}, {"limit": 51}, {"offset": -1}):
            assert (await http.get(path, params=params, headers=customer)).status_code == 422


@pytest.mark.anyio
async def test_summary_is_a_static_route_reserved_for_internal_readers():
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        path = "/v1/orders/summary"
        assert (await http.get(path)).status_code == 401
        for role in (Role.CUSTOMER, Role.CATALOG_MANAGER):
            assert (await http.get(path, headers={"X-User-Id": "user", "X-User-Role": role})).status_code == 403


@pytest.mark.anyio
async def test_summary_binds_configured_windows_and_returns_sales_window(monkeypatch):
    variables = {
        "ORDER_SUMMARY_HOURLY_WINDOW_HOURS": 4,
        "ORDER_SUMMARY_PAYMENT_WINDOW_HOURS": 3,
        "ORDER_SUMMARY_PAYMENT_MIN_ORDERS": 2,
        "ORDER_SUMMARY_SALES_WINDOW_HOURS": 8,
    }
    for key, value in variables.items():
        monkeypatch.setenv(key, str(value))

    database = Database()
    row = {
        "orders_total": 0, "orders_today": 0, "revenue_gbp": Decimal("0.00"),
        "hourly": [], "payment_failure_rate_percent": None, "units_per_hour_by_sku": {},
    }
    result = Mock()
    result.mappings.return_value.one.return_value = row
    database.execute = AsyncMock(return_value=result)
    app = create_app()
    app.state.orders = PostgresOrders(database, Settings.model_validate({"ORDERS_DB_PASSWORD": "test"}))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        response = await http.get("/v1/orders/summary", headers={"X-User-Id": "user", "X-User-Role": Role.ANALYST})
    assert response.status_code == 200
    assert response.json()["sales_window_hours"] == 8
    statement, params = database.execute.call_args.args
    expected = {
        "hourly_window_hours": 4, "payment_window_hours": 3,
        "payment_min_orders": 2, "sales_window_hours": 8,
    }
    assert {key: params[key] for key in expected} == expected
    assert set(expected) <= set(statement.compile().params)


@pytest.mark.anyio
async def test_saga_checkpoint_counts_a_compensation_once_after_repository_restart():
    from dataclasses import replace
    from datetime import UTC, datetime

    from market_common.telemetry import get_metrics_registry
    from market_order.domain.models import Reason, Saga, Step

    database = Database()
    database.db.create_function("clock_timestamp", 0, lambda: "2026-05-01T00:00:00Z")
    database.db.executescript("""
        CREATE TABLE orders.saga_instances (order_id TEXT PRIMARY KEY, owner TEXT, step TEXT,
            reason TEXT, response_code INTEGER, updated_at TEXT);
        INSERT INTO orders.saga_instances (order_id, owner, step) VALUES ('ORD_SOURCE', 'owner', 'PAYING');
    """)
    saga = Saga("ORD_SOURCE", datetime(2026, 1, 1, tzinfo=UTC), "customer-source",
                (Line("sku", 2),), Decimal("20.00"), "owner", step=Step.PAYING)
    registry = get_metrics_registry(create_app())
    await PostgresOrders(database, metrics_registry=registry).checkpoint(saga, Step.RELEASING, Reason.STOCK_UNAVAILABLE)

    assert registry.get_sample_value("market_saga_orders_total", {"state": "RELEASING"}) == 1
    assert registry.get_sample_value("market_saga_compensations_total", {"reason": "stock_unavailable"}) == 1

    restarted_registry = get_metrics_registry(create_app())
    replayed = replace(saga)
    await PostgresOrders(database, metrics_registry=restarted_registry).checkpoint(
        replayed, Step.RELEASING, Reason.STOCK_UNAVAILABLE
    )

    assert restarted_registry.get_sample_value("market_saga_orders_total", {"state": "RELEASING"}) is None
    assert restarted_registry.get_sample_value(
        "market_saga_compensations_total", {"reason": "stock_unavailable"}
    ) is None
