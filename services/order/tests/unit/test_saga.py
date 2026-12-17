import copy
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from market_common.roles import Role
from market_order.adapters.dependencies import Dependency
from market_order.adapters.gateways import HttpCatalog
from market_order.application.ports import Catalog
from market_order.application.saga import OrderService
from market_order.config import Settings
from market_order.domain.models import (
    BodyMismatch,
    CatalogUnavailable,
    Conflict,
    InvalidOrder,
    Line,
    PaymentOutcome,
    Reason,
    Saga,
    Step,
    event,
    fingerprint,
)
from market_order.main import create_app


class MemoryOrders:
    def __init__(self):
        self.keys = {}
        self.sagas = {}
        self.statuses = {}
        self.outbox = []
        self.clock = 0
        self.touched = {}

    async def replay(self, customer_id, key, lines):
        record = self.keys.get((customer_id, key))
        if record is None:
            return None
        digest, _, reply = record
        if digest != fingerprint(lines):
            raise BodyMismatch()
        if reply is None:
            raise Conflict()
        return copy.deepcopy(reply)

    async def begin(self, customer_id, key, lines, total, simulate_failure):
        reply = await self.replay(customer_id, key, lines)
        if reply is not None:
            return reply
        saga = Saga(
            str(uuid4()), datetime.now(UTC), customer_id, lines, total, "owner", simulate_failure=simulate_failure
        )
        self.keys[(customer_id, key)] = (fingerprint(lines), saga.order_id, None)
        self.sagas[saga.order_id] = copy.deepcopy(saga)
        self.statuses[saga.order_id] = "PENDING"
        self.touched[saga.order_id] = self.clock
        return saga

    async def checkpoint(self, saga, step, reason=None, code=None):
        saga.step, saga.reason, saga.response_code = step, reason, code
        self.sagas[saga.order_id] = copy.deepcopy(saga)
        self.touched[saga.order_id] = self.clock

    async def remember(self, saga, reply):
        for key, (digest, order_id, old) in self.keys.items():
            if order_id == saga.order_id and old is None:
                self.keys[key] = (digest, order_id, copy.deepcopy(reply))

    async def finish(self, saga, confirmed, reason, reply):
        if self.statuses[saga.order_id] != "PENDING":
            return
        self.statuses[saga.order_id] = "CONFIRMED" if confirmed else "CANCELLED"
        self.outbox.append(event(saga, confirmed, reason))
        await self.remember(saga, reply)
        await self.checkpoint(saga, Step.DONE)

    async def claim_stale(self, seconds, active):
        for order_id, saga in self.sagas.items():
            if saga.step != Step.DONE and order_id not in active and self.clock - self.touched[order_id] >= seconds:
                self.touched[order_id] = self.clock
                return copy.deepcopy(saga)
        return None


class Inventory:
    def __init__(self):
        self.calls = []
        self.fail_confirm = self.fail_release = False
        self.stock = True

    async def reserve(self, saga):
        self.calls.append("reserve")
        return self.stock

    async def confirm(self, saga):
        self.calls.append("confirm")
        return not self.fail_confirm

    async def release(self, saga):
        self.calls.append("release")
        return not self.fail_release


class Payment:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    async def pay(self, saga):
        self.calls.append(saga.order_id)
        return self.outcomes.pop(0)


class EmptyCatalog:
    async def prices(self, skus):
        return {}


EMPTY_CATALOG = EmptyCatalog()


def service(*outcomes, catalog=EMPTY_CATALOG, stub_price_allowed=True):
    database, inventory, payment = MemoryOrders(), Inventory(), Payment(*outcomes)
    return (OrderService(database, inventory, payment, Decimal("10.00"), 60, catalog=catalog,
                         stub_price_allowed=stub_price_allowed),
            database, inventory, payment)


LINES = (Line("sku", 2),)


@pytest.mark.anyio
async def test_local_environment_prices_unquoted_sku_at_the_stub_price():
    catalog = AsyncMock(spec=Catalog)
    catalog.prices.return_value = {"a": Decimal("7.25")}
    app, database, _, _ = service(PaymentOutcome.CAPTURED, catalog=catalog)

    result = await app.create("client", "key", (Line("a", 2), Line("unknown", 1)), False)

    assert result.code == 201
    order, = database.sagas.values()
    assert order.total == Decimal("24.50")
    assert {line.sku: line.unit_price_gbp for line in order.lines} == {
        "a": Decimal("7.25"), "unknown": Decimal("10.00"),
    }
    catalog.prices.assert_awaited_once_with(("a", "unknown"))


@pytest.mark.anyio
@pytest.mark.parametrize("lines", [
    (Line("unknown", 1),),
    (Line("a", 2), Line("unknown", 1)),
])
async def test_outside_local_an_sku_missing_from_the_catalog_refuses_the_whole_order(lines):
    catalog = AsyncMock(spec=Catalog)
    catalog.prices.return_value = {"a": Decimal("7.25")}
    app, database, inventory, payment = service(PaymentOutcome.CAPTURED, catalog=catalog, stub_price_allowed=False)

    with pytest.raises(InvalidOrder, match="unknown"):
        await app.create("client", "key", lines, False)

    assert not database.sagas, "aucune commande ni saga n'est enregistrée"
    assert not inventory.calls, "aucun stock n'est réservé"
    assert not payment.calls, "aucun paiement n'est demandé"


@pytest.mark.anyio
async def test_outside_local_every_quoted_sku_is_priced_by_the_catalog_only():
    catalog = AsyncMock(spec=Catalog)
    catalog.prices.return_value = {"a": Decimal("7.25"), "b": Decimal("1.10")}
    app, database, _, _ = service(PaymentOutcome.CAPTURED, catalog=catalog, stub_price_allowed=False)

    result = await app.create("client", "key", (Line("a", 2), Line("b", 1)), False)

    assert result.code == 201
    order, = database.sagas.values()
    assert order.total == Decimal("15.60")
    assert {line.sku: line.unit_price_gbp for line in order.lines} == {"a": Decimal("7.25"), "b": Decimal("1.10")}


@pytest.mark.anyio
async def test_order_replays_saved_response_without_calling_unavailable_catalog():
    catalog = AsyncMock(spec=Catalog)
    catalog.prices.return_value = {}
    app, _, inventory, payment = service(PaymentOutcome.CAPTURED, catalog=catalog)
    result = await app.create("client", "key", LINES, False)
    assert result.code == 201

    catalog.prices.reset_mock()
    catalog.prices.side_effect = CatalogUnavailable("catalogue inaccessible")
    replay = await app.create("client", "key", LINES, False)

    assert replay == result
    catalog.prices.assert_not_called()
    assert inventory.calls == ["reserve", "confirm"]
    assert len(payment.calls) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("catalog_response", [
    httpx.ConnectError("catalogue inaccessible"),
    httpx.Response(200, json={"items": [{"sku": "sku", "amount": "12.50", "currency": "EUR"}]}),
])
async def test_catalog_failure_cannot_start_a_saga_or_charge_the_stub_price(catalog_response):
    calls = []

    async def respond(request):
        calls.append(request)
        if isinstance(catalog_response, Exception):
            raise catalog_response
        return catalog_response

    repository, inventory, payment = MemoryOrders(), Inventory(), Payment()
    settings = Settings.model_validate({"ORDERS_DB_PASSWORD": "unit-only", "retry_backoff_seconds": 0})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as catalog_http:
        catalog = HttpCatalog(Dependency("catalog", str(settings.catalog_url), 1, catalog_http, settings))
        app = create_app()
        app.state.service = OrderService(repository, inventory, payment, Decimal("10.00"), 60, catalog=catalog)
        headers = {"X-User-Id": "user", "X-User-Role": Role.CUSTOMER, "Idempotency-Key": "key"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            response = await http.post("/v1/orders", json={"lines": [{"sku": "sku", "quantity": 2}]}, headers=headers)
    assert response.status_code == 503
    assert len(calls) == (settings.retry_attempts if isinstance(catalog_response, Exception) else 1)
    assert not (repository.keys or inventory.calls or payment.calls)


@pytest.mark.anyio
async def test_saga_compensates_reservation_when_payment_is_declined():
    app, database, inventory, payment = service(PaymentOutcome.DECLINED)
    result = await app.create("client", "key", LINES, False)
    assert result.code == 201 and result.body["status"] == "CANCELLED"
    assert inventory.calls == ["reserve", "release"]
    assert database.outbox[0]["payload"]["reason"] == Reason.PAYMENT_DECLINED
    replay = await app.create("client", "key", LINES, False)
    assert replay == result and len(payment.calls) == 1 and len(database.outbox) == 1


@pytest.mark.anyio
async def test_body_mismatch_replay_has_no_inventory_effect():
    app, _, inventory, _ = service(PaymentOutcome.CAPTURED)
    await app.create("client", "key", LINES, False)
    before = inventory.calls.copy()
    with pytest.raises(BodyMismatch):
        await app.create("client", "key", (Line("other", 1),), False)
    assert inventory.calls == before


@pytest.mark.anyio
async def test_unknown_payment_outcome_keeps_order_pending_until_recovery():
    import asyncio

    import httpx
    from market_order.adapters.dependencies import Dependency
    from market_order.adapters.gateways import HttpPayment
    from market_order.config import Settings

    clock, captured, requests = [0.0], [False], []

    async def respond(request):
        requests.append(request)
        if not captured[0]:
            await asyncio.Event().wait()  # annulé par le vrai délai de market_common
        return httpx.Response(201, json={"status": "CAPTURED", "payment_id": "pay"})

    database, inventory = MemoryOrders(), Inventory()
    config = Settings.model_validate(
        {"ORDERS_DB_PASSWORD": "unit-only", "retry_attempts": 1, "breaker_failure_threshold": 1}
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        dependency = Dependency("payment", "http://payment", 0.01, http, config, clock=lambda: clock[0])
        app = OrderService(database, inventory, HttpPayment(dependency, "local"), Decimal("10.00"), 60,
                           catalog=EMPTY_CATALOG, stub_price_allowed=True)
        result = await app.create("client", "key", LINES, False)
        assert result.code == 503 and result.body["status"] == "PENDING"
        assert inventory.calls == ["reserve"] and database.outbox == []
        order_id = result.body["id"]
        assert database.sagas[order_id].step == Step.PAYING
        captured[0], clock[0], database.clock = True, 6, 61
        assert await app.recover_once()
        assert database.statuses[order_id] == "CONFIRMED"
        assert inventory.calls == ["reserve", "confirm"]
        assert [r.headers["Idempotency-Key"] for r in requests] == [order_id, order_id]
        assert len(database.outbox) == 1 and database.outbox[0]["event_type"] == "OrderConfirmed"
        assert not await app.recover_once()
        assert await app.create("client", "key", LINES, False) == result


@pytest.mark.anyio
async def test_unknown_payment_is_never_compensated_when_recovery_cannot_connect():
    app, database, inventory, _ = service(PaymentOutcome.UNKNOWN, PaymentOutcome.NOT_SENT)
    result = await app.create("client", "key", LINES, False)
    database.clock = 61
    assert await app.recover_once()
    assert database.statuses[result.body["id"]] == "PENDING"
    assert inventory.calls == ["reserve"] and database.outbox == []


@pytest.mark.anyio
async def test_payment_known_not_sent_is_cancelled_only_after_release():
    app, database, inventory, _ = service(PaymentOutcome.NOT_SENT)
    inventory.fail_release = True
    pending = await app.create("client", "key", LINES, False)
    assert pending.code == 503 and pending.body["status"] == "PENDING"
    assert not database.outbox
    database.clock = 61
    inventory.fail_release = False
    await app.recover_once()
    assert database.statuses[pending.body["id"]] == "CANCELLED"
    assert len(database.outbox) == 1
    assert await app.create("client", "key", LINES, False) == pending


@pytest.mark.anyio
async def test_captured_payment_is_confirmed_on_recovery_never_released():
    app, database, inventory, payment = service(PaymentOutcome.CAPTURED)
    inventory.fail_confirm = True
    result = await app.create("client", "key", LINES, False)
    assert result.body["status"] == "PENDING" and database.outbox == []
    assert database.sagas[result.body["id"]].step == Step.CAPTURED
    database.clock = 61
    inventory.fail_confirm = False
    await app.recover_once()
    assert database.statuses[result.body["id"]] == "CONFIRMED"
    assert "release" not in inventory.calls and len(payment.calls) == 1


@pytest.mark.anyio
async def test_active_request_is_excluded_from_recovery_even_when_old():
    app, database, inventory, _ = service()
    saga = await database.begin("client", "key", LINES, Decimal("20.00"), False)
    database.clock = 1000
    app.active.add(saga.order_id)
    assert not await app.recover_once()
    assert inventory.calls == [] and database.outbox == []


@pytest.mark.anyio
async def test_inflight_key_is_visible_and_recovery_never_takes_active_request():
    import asyncio

    entered, proceed = asyncio.Event(), asyncio.Event()
    app, database, inventory, _ = service()

    class SlowPayment:
        async def pay(self, saga):
            entered.set()
            await proceed.wait()
            return PaymentOutcome.CAPTURED

    app.payment = SlowPayment()
    task = asyncio.create_task(app.create("client", "key", LINES, False))
    await entered.wait()
    with pytest.raises(Conflict):
        await app.create("client", "key", LINES, False)
    database.clock = 10000
    assert not await app.recover_once()
    assert inventory.calls == ["reserve"]
    proceed.set()
    result = await task
    assert result.body["status"] == "CONFIRMED" and len(database.outbox) == 1


@pytest.mark.anyio
async def test_released_reservation_replay_never_starts_payment():
    import httpx
    from market_order.adapters.dependencies import Dependency
    from market_order.adapters.gateways import HttpInventory
    from market_order.config import Settings

    app, database, _, payment = service(PaymentOutcome.CAPTURED)
    paths = []

    async def respond(request):
        paths.append(request.url.path)
        if request.url.path == "/v1/reservations":
            return httpx.Response(201, json={"status": "RELEASED"})
        assert request.url.path.endswith("/release")
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        config = Settings.model_validate({"ORDERS_DB_PASSWORD": "unit-only"})
        app.inventory = HttpInventory(Dependency("inventory", "http://inventory", 1, http, config))
        result = await app.create("client", "key", LINES, False)
    assert result.code == 503 and result.body["status"] == "CANCELLED"
    assert payment.calls == []
    assert len(paths) == 2 and paths[1].endswith("/release")
    assert len(database.outbox) == 1
    assert database.outbox[0]["event_type"] == "OrderCancelled"


class SellerInventory(Inventory):
    async def reserve(self, saga):
        accepted = await super().reserve(saga)
        if accepted:
            saga.lines = tuple(Line(item.sku, item.quantity, "seller-a") for item in saga.lines)
        return accepted


class Delivery:
    def __init__(self):
        self.calls = []

    async def create(self, saga):
        self.calls.append((saga.order_id, saga.customer_id, copy.deepcopy(saga.lines)))
        return True


def shipping_service(delivery, *, seller_present=True):
    database = MemoryOrders()
    inventory = SellerInventory() if seller_present else Inventory()
    payment = Payment(PaymentOutcome.CAPTURED)
    return (OrderService(database, inventory, payment, Decimal("10.00"), 60, delivery=delivery,
                         catalog=EMPTY_CATALOG, stub_price_allowed=True),
            database, inventory, payment)


@pytest.mark.anyio
async def test_shipments_step_creates_one_call_per_order_with_seller_per_line():
    import json

    import httpx
    from market_order.adapters.dependencies import Dependency
    from market_order.adapters.gateways import HttpDelivery, HttpInventory
    from market_order.config import Settings

    calls = []
    lines = (Line("a", 1), Line("a", 2), Line("b", 1))

    async def respond(request):
        calls.append(request)
        if request.url.path == "/v1/reservations":
            return httpx.Response(201, json={"status": "RESERVED", "lines": [
                {"sku": "a", "quantity": 3, "seller_id": "seller-a"},
                {"sku": "b", "quantity": 1, "seller_id": "seller-b"}]})
        if request.url.path.endswith("/confirm"):
            return httpx.Response(204)
        assert request.url.path == "/v1/shipments"
        body = json.loads(request.content)
        return httpx.Response(201, json=[{"id": "shipment-" + seller, "order_id": body["order_id"],
                                         "seller_id": seller} for seller in ("seller-a", "seller-b")])

    config = Settings.model_validate({"ORDERS_DB_PASSWORD": "unit-only", "delivery_url": "http://delivery"})
    database, payment = MemoryOrders(), Payment(PaymentOutcome.CAPTURED)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        app = OrderService(database, HttpInventory(Dependency("inventory", "http://inventory", 1, http, config)),
                           payment, Decimal("10.00"), 60,
                           catalog=EMPTY_CATALOG, stub_price_allowed=True,
                           delivery=HttpDelivery(Dependency("delivery", config.delivery_url, 1, http, config)))
        result = await app.create("customer-a", "key", lines, False)
        assert result.code == 201 and result.body["status"] == "CONFIRMED"
        replay = await app.create("customer-a", "key", lines, False)
        assert replay == result
    shipments = [request for request in calls if request.url.path == "/v1/shipments"]
    assert len(shipments) == 1 and len(calls) == 3
    body = json.loads(shipments[0].content)
    assert body == {"order_id": result.body["id"], "customer_id": "customer-a", "lines": [
        {"sku": "a", "quantity": 1, "seller_id": "seller-a"},
        {"sku": "a", "quantity": 2, "seller_id": "seller-a"},
        {"sku": "b", "quantity": 1, "seller_id": "seller-b"}]}
    assert [item.seller_id for item in database.sagas[result.body["id"]].lines] == ["seller-a", "seller-a", "seller-b"]
    assert len(database.outbox) == 1 and database.outbox[0]["event_type"] == "OrderConfirmed"


@pytest.mark.anyio
async def test_delivery_unavailable_after_capture_keeps_order_pending_until_recovery():
    import httpx
    from market_order.adapters.dependencies import Dependency
    from market_order.adapters.gateways import HttpDelivery
    from market_order.config import Settings

    requests, available, clock = [], [False], [0.0]

    async def respond(request):
        import json

        requests.append(request)
        if not available[0]:
            raise httpx.ConnectError("delivery indisponible")
        body = json.loads(request.content)
        return httpx.Response(201, json=[{"id": "shipment", "order_id": body["order_id"], "seller_id": "seller-a"}])

    config = Settings.model_validate({"ORDERS_DB_PASSWORD": "unit-only", "retry_backoff_seconds": 0})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        dependency = Dependency("delivery", "http://delivery", .1, http, config, clock=lambda: clock[0])
        app, database, inventory, payment = shipping_service(HttpDelivery(dependency))
        result = await app.create("customer-a", "key", LINES, False)
        order_id = result.body["id"]
        assert result.code == 503 and result.body["status"] == "PENDING"
        assert database.sagas[order_id].step == Step.SHIPPING
        assert inventory.calls == ["reserve", "confirm"] and len(payment.calls) == 1 and database.outbox == []
        assert len(requests) == config.retry_attempts
        available[0], clock[0], database.clock = True, 6, 61
        assert await app.recover_once()
        assert database.statuses[order_id] == "CONFIRMED"
        assert inventory.calls == ["reserve", "confirm"] and len(payment.calls) == 1
        assert len(database.outbox) == 1 and database.outbox[0]["event_type"] == "OrderConfirmed"
        assert not await app.recover_once()
        assert await app.create("customer-a", "key", LINES, False) == result
        assert len(requests) == config.retry_attempts + 1
        assert all(request.content == requests[0].content for request in requests)


@pytest.mark.anyio
async def test_empty_delivery_url_skips_step_in_local_and_refuses_start_elsewhere(caplog):
    from market_order.config import Settings
    from pydantic import ValidationError

    config = Settings.model_validate({"ORDERS_DB_PASSWORD": "unit-only", "environment": "local", "delivery_url": ""})
    assert config.delivery_url == "" and config.delivery_timeout_seconds == 1
    app, database, inventory, _ = service(PaymentOutcome.CAPTURED)
    reply = await app.create("customer-a", "key", LINES, False)  # Vendeur absent : permis seulement si étape inactive.
    assert reply.body["status"] == "CONFIRMED" and len(database.outbox) == 1
    assert inventory.calls == ["reserve", "confirm"] and "DELIVERY_URL vide" in caplog.text
    with pytest.raises(ValidationError, match="DELIVERY_URL"):
        Settings.model_validate({"ORDERS_DB_PASSWORD": "unit-only", "environment": "production", "delivery_url": " "})
    assert Settings.model_validate({"ORDERS_DB_PASSWORD": "unit-only", "environment": "production",
                                    "delivery_url": "http://delivery"}).delivery_url == "http://delivery"


@pytest.mark.anyio
@pytest.mark.parametrize("status", [409, 422])
async def test_delivery_4xx_keeps_shipping_pending_without_retry_or_breaker_failure(status, caplog):
    import httpx
    from market_common.resilience import CircuitState
    from market_order.adapters.dependencies import Dependency
    from market_order.adapters.gateways import HttpDelivery
    from market_order.config import Settings

    calls = []

    async def respond(request):
        calls.append(request)
        return httpx.Response(status)

    config = Settings.model_validate({"ORDERS_DB_PASSWORD": "unit-only", "retry_backoff_seconds": 0})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        dependency = Dependency("delivery", "http://delivery", .1, http, config)
        app, database, inventory, payment = shipping_service(HttpDelivery(dependency))
        reply = await app.create("customer-a", "key", LINES, False)
        for _ in range(config.breaker_failure_threshold - 1):
            database.clock += 61
            assert await app.recover_once()
        assert len(calls) == config.breaker_failure_threshold
        assert dependency.breaker.state == CircuitState.CLOSED
        assert database.sagas[reply.body["id"]].step == Step.SHIPPING and not database.outbox
        assert inventory.calls == ["reserve", "confirm"] and len(payment.calls) == 1
        assert any(record.levelname == "ERROR" and str(status) in record.message for record in caplog.records)


@pytest.mark.anyio
async def test_missing_seller_keeps_shipping_pending_without_calling_delivery(caplog):
    delivery = Delivery()
    app, database, inventory, payment = shipping_service(delivery, seller_present=False)
    reply = await app.create("customer-a", "key", LINES, False)
    assert reply.code == 503 and reply.body["status"] == "PENDING"
    assert database.sagas[reply.body["id"]].step == Step.SHIPPING
    database.clock = 61
    assert await app.recover_once()
    assert not delivery.calls and not database.outbox
    assert inventory.calls == ["reserve", "confirm"] and len(payment.calls) == 1
    assert any(record.levelname == "ERROR" and "vendeur" in record.message.lower() for record in caplog.records)


@pytest.mark.anyio
async def test_duplicate_shipment_ids_cannot_confirm_a_multi_seller_order():
    import json

    import httpx
    from market_order.adapters.dependencies import Dependency
    from market_order.adapters.gateways import HttpDelivery
    from market_order.config import Settings

    class DistinctInventory(SellerInventory):
        async def reserve(self, saga):
            result = await super().reserve(saga)
            saga.lines = tuple(Line(item.sku, item.quantity, "seller-" + item.sku) for item in saga.lines)
            return result

    async def respond(request):
        body = json.loads(request.content)
        return httpx.Response(201, json=[{"id": "same-shipment", "order_id": body["order_id"],
                                         "seller_id": seller} for seller in ("seller-a", "seller-b")])

    config = Settings.model_validate({"ORDERS_DB_PASSWORD": "unit-only"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        database, inventory, payment = MemoryOrders(), DistinctInventory(), Payment(PaymentOutcome.CAPTURED)
        app = OrderService(database, inventory, payment, Decimal("10.00"), 60,
                           catalog=EMPTY_CATALOG, stub_price_allowed=True,
                           delivery=HttpDelivery(Dependency("delivery", "http://delivery", 1, http, config)))
        result = await app.create("customer", "key", (Line("a", 1), Line("b", 1)), False)
    assert result.code == 503 and result.body["status"] == "PENDING"
    assert database.sagas[result.body["id"]].step == Step.SHIPPING and not database.outbox
    assert inventory.calls == ["reserve", "confirm"] and len(payment.calls) == 1


# --- Promotions (ADR 0016) : le prix payé est le prix effectif du catalogue au moment de la création ---


class RecordingPayment(Payment):
    """Garde le montant réellement présenté au paiement."""

    def __init__(self, *outcomes):
        super().__init__(*outcomes)
        self.amounts = []

    async def pay(self, saga):
        self.amounts.append(saga.total)
        return await super().pay(saga)


def promo_item(sku, amount, list_amount=None, percent=None, ends_at=None):
    return {"sku": sku, "title": sku, "amount": amount, "currency": "GBP", "list_amount": list_amount,
            "discount_percent": percent, "promotion_ends_at": ends_at}


def http_catalog_service(responses, payment):
    """Service d'`order` branché sur un vrai `HttpCatalog` dont les réponses successives sont `responses`."""
    queue = list(responses)

    async def respond(request):
        return httpx.Response(200, json={"items": queue.pop(0)})

    settings = Settings.model_validate({"ORDERS_DB_PASSWORD": "unit-only", "retry_backoff_seconds": 0})
    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    catalog = HttpCatalog(Dependency("catalog", str(settings.catalog_url), 1, client, settings))
    database = MemoryOrders()
    return OrderService(database, Inventory(), payment, Decimal("10.00"), 60, catalog=catalog), database, client


@pytest.mark.anyio
async def test_paid_amount_is_the_discounted_amount_displayed_by_the_catalog():
    # Affiché : 8.00 (au lieu de 10.00, remise de 20 %) et 4.50 (au lieu de 4.50, sans remise).
    shown = [promo_item("a", "8.00", "10.00", 20, "2026-12-31T00:00:00Z"), promo_item("b", "4.50")]
    payment = RecordingPayment(PaymentOutcome.CAPTURED)
    app, database, client = http_catalog_service([shown], payment)
    async with client:
        result = await app.create("client", "key", (Line("a", 3), Line("b", 2)), False)

    assert result.code == 201
    order, = database.sagas.values()
    displayed_total = Decimal("8.00") * 3 + Decimal("4.50") * 2
    assert displayed_total == Decimal("33.00")
    assert order.total == displayed_total
    assert payment.amounts == [displayed_total]  # le montant payé n'est pas celui du prix catalogue (39.00)
    assert {line.sku: line.unit_price_gbp for line in order.lines} == {"a": Decimal("8.00"), "b": Decimal("4.50")}


@pytest.mark.anyio
async def test_expired_promotion_between_display_and_order_charges_the_price_at_creation():
    # Le client a vu 8.00 ; la remise a expiré avant la création : le catalogue renvoie alors 10.00.
    # Limite documentée (ADR 0016) : le client paie le prix du moment de la création, pas celui qu'il a vu.
    seen_by_customer = Decimal("8.00")
    at_creation = [promo_item("a", "10.00")]
    payment = RecordingPayment(PaymentOutcome.CAPTURED)
    app, database, client = http_catalog_service([at_creation], payment)
    async with client:
        result = await app.create("client", "key", (Line("a", 1),), False)

    assert result.code == 201
    order, = database.sagas.values()
    assert order.total == Decimal("10.00") != seen_by_customer
    assert payment.amounts == [Decimal("10.00")]
    assert order.lines[0].unit_price_gbp == Decimal("10.00")


@pytest.mark.anyio
async def test_replay_after_promotion_expiry_keeps_the_price_paid_at_creation():
    payment = RecordingPayment(PaymentOutcome.CAPTURED)
    app, database, client = http_catalog_service([[promo_item("a", "8.00", "10.00", 20, "2026-12-31T00:00:00Z")]],
                                                 payment)
    async with client:
        first = await app.create("client", "key", (Line("a", 1),), False)
        replay = await app.create("client", "key", (Line("a", 1),), False)  # aucune seconde lecture du catalogue

    assert replay == first
    assert payment.amounts == [Decimal("8.00")]
    assert next(iter(database.sagas.values())).total == Decimal("8.00")
