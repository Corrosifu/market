import asyncio
import hashlib
import hmac
import json
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from market_dashboard_api.adapters.http import SourceUnavailable
from market_dashboard_api.adapters.realtime import HubWindow, Realtime
from market_dashboard_api.api import routes
from market_dashboard_api.application.dashboard import Dashboard
from market_dashboard_api.config import Settings
from market_dashboard_api.main import app, create_app

ANALYST = {"X-User-Id": "lecteur", "X-User-Role": "analyst"}
ADMIN = {"X-User-Id": "gestionnaire", "X-User-Role": "admin"}
DATE = "2026-11-28T10:00:00Z"
TEST_KEY = "test-key" * 4


class Sources:
    def __init__(self) -> None:
        self.calls: Counter[str] = Counter()
        self.order_failures = 0
        self.missing_customer = False
        self.delivery_down = False
        self.hub_held = 1599
        self.catalog_down = False
        self.now = 0.0
        self.sales_rates = {"LIMIT": 1.5}
        self.stock = [
            {"sku": "ZERO", "available": 0, "reserved": 3},
            {"sku": "LIMIT", "available": 12, "reserved": 0},
            *({"sku": f"OK-{i}", "available": 13, "reserved": 0} for i in range(99)),
        ]

    def clock(self) -> float:
        return self.now

    async def get(self, url: str, headers: dict[str, str]) -> tuple[int, bytes]:
        assert headers == {"X-User-Id": "dashboard-api", "X-User-Role": "service_account"}
        request = urlsplit(url)
        path = request.path
        query = parse_qs(request.query)
        self.calls[path] += 1
        status = 200
        body: object
        match path:
            case "/v1/orders/summary":
                if self.order_failures:
                    self.order_failures -= 1
                    return 503, b""
                body = {
                    "orders_total": 2, "orders_today": 1, "revenue_gbp": "19.99",
                    "hourly": [{"hour": "2026-11-28T09:00:00Z", "orders": 2}, {"hour": DATE, "orders": 4}],
                    "payment_failure_rate_percent": 10, "units_per_hour_by_sku": self.sales_rates,
                    "sales_window_hours": 8,
                }
            case "/v1/orders":
                assert query == {"limit": ["50"], "offset": ["0"]}
                body = {"total": 3, "items": [
                    {"id": "o1", "status": "CONFIRMED", "created_at": DATE, "total_gbp": "13.00", "lines": [
                        {"sku": "LIMIT", "quantity": 3, "unit_price_gbp": "4.00"},
                        {"sku": "LEGACY", "quantity": 1},
                     ],
                     **({} if self.missing_customer else {"customer_id": "client-prive"})},
                    {"id": "o2", "status": "CANCELLED", "created_at": DATE, "total_gbp": "6.99",
                     "customer_id": "client-prive",
                     "lines": [{"sku": "LIMIT", "quantity": 2, "unit_price_gbp": "3.50"}]},
                ]}
            case "/v1/hubs":
                if self.delivery_down:
                    raise OSError("livraison indisponible")
                body = {"items": [{"hub_id": "H1", "capacity": 2000, "held": self.hub_held, "status": "OPEN"}]}
            case "/v1/shipments/delays":
                assert query == {"threshold_minutes": ["90"]}
                body = {"threshold_minutes": 90, "items": [
                    {"shipment_id": "s1", "hub_id": None, "status": "PICKING",
                     "last_event_at": DATE, "delay_minutes": 90},
                ]}
            case "/v1/shipments/by-orders":
                assert query == {"order_ids": ["o1,o2"]}
                body = {"items": [{"order_id": "o1", "state": "IN_TRANSIT"}, {"order_id": "o2", "state": "DELIVERED"}]}
            case "/v1/inventory":
                assert query["limit"] == ["100"]
                offset = int(query["offset"][0])
                body = {"items": self.stock[offset:offset + 100], "total": len(self.stock)}
            case "/v1/catalog/prices":
                if self.catalog_down:
                    return 503, b""
                skus = query["skus"][0].split(",")
                assert len(skus) <= 50
                body = {"items": [{"sku": "LIMIT", "title": "Cahier"}] if "LIMIT" in skus else []}
            case "/readyz":
                self.calls[f"/readyz:{request.hostname}"] += 1
                if request.hostname == "delivery":
                    raise OSError("livraison indisponible")
                status = 503 if request.hostname == "auth" else 200
                body = {}
            case _:
                raise AssertionError(url)
        return status, json.dumps(body).encode()


@contextmanager
def dashboard_client(sources: Sources) -> Iterator[TestClient]:
    settings = Settings.model_validate({
        "pseudonymization_key": TEST_KEY,
        "dashboard_db_password": "",
        "hub_saturation_threshold": 0.8,
        "hub_window_minutes": 7,
        "hub_watermark_minutes": 9,
        "shipment_delay_minutes": 90,
        "stock_tension_threshold": 12,
        "dashboard_sse_interval_seconds": 0.02,
    })
    with TestClient(create_app(settings=settings, request_http=sources.get, clock=sources.clock)) as client:
        yield client


@pytest.fixture
def dashboard() -> Iterator[tuple[TestClient, Sources]]:
    sources = Sources()
    with dashboard_client(sources) as client:
        yield client, sources


def event(client: TestClient) -> dict:
    response = client.get("/v1/dashboard/stream?once=1", headers=ANALYST)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text.startswith("data: ") and response.text.endswith("\n\n")
    assert len(response.text.splitlines()) == 2
    return json.loads(response.text.removeprefix("data: "))


def test_overview_calculates_figures_and_alerts(dashboard: tuple[TestClient, Sources]) -> None:
    client, _ = dashboard
    response = client.get("/v1/dashboard/overview", headers=ANALYST)
    assert response.status_code == 200
    body = response.json()
    assert (body["orders_today"], body["orders_total"], body["revenue_gbp"]) == (1, 2, "19.99")
    assert body["average_basket_gbp"] == "10.00"
    assert body["out_of_stock_rate_percent"] == 1.0
    assert body["saturated_hubs"] == body["delayed_shipments"] == 1
    assert body["payment_failure_rate_percent"] == 10
    assert body["hourly"][-1] == {"hour": DATE, "orders": 4}
    assert body["sales_window_hours"] == 8
    assert body["stock_tension"] == [
        {"sku": "LIMIT", "title": "Cahier", "available": 12, "units_per_hour": 1.5,
         "level": "tension", "hours_to_stockout": 8.0},
        {"sku": "ZERO", "title": "ZERO", "available": 0, "units_per_hour": 0.0,
         "level": "critical", "hours_to_stockout": None},
    ]
    assert {alert["kind"] for alert in body["alerts"]} == {"stock", "hub_saturation", "delay", "payment", "spike"}


def test_overview_returns_all_stock_by_time_to_stockout_then_available_units() -> None:
    sources = Sources()
    sources.sales_rates = {"FAST": 24, "EMPTY": 1, **{f"SOLD-{i}": i for i in range(1, 9)}}
    sources.stock = [
        {"sku": sku, "available": available, "reserved": 0}
        for sku, available in [
            ("IDLE-12", 12), ("FAST", 12), ("EMPTY", 0), ("IDLE-1", 1), ("ABOVE", 13),
            *((f"SOLD-{i}", i) for i in reversed(range(1, 9))),
        ]
    ]
    with dashboard_client(sources) as client:
        body = client.get("/v1/dashboard/overview", headers=ANALYST).json()
        frame = event(client)
    rows = body["stock_tension"]
    assert [row["sku"] for row in rows] == [
        "EMPTY", "FAST", *(f"SOLD-{i}" for i in range(1, 9)), "IDLE-1", "IDLE-12",
    ]
    assert [row["hours_to_stockout"] for row in rows] == [0, 0.5, *([1] * 8), None, None]
    for alerts in (body["alerts"], frame["alerts"]):
        assert any(alert["kind"] == "stock" and "IDLE-12" in alert["message"] for alert in alerts)


def test_hubs_use_configured_threshold_after_rounding(dashboard: tuple[TestClient, Sources]) -> None:
    client, _ = dashboard
    body = client.get("/v1/dashboard/hubs", headers=ANALYST).json()
    assert body["saturation_threshold_percent"] == 80
    assert body["items"] == [
        {"hub_id": "H1", "capacity": 2000, "held": 1599, "fill_percent": 80, "status": "SATURATED", "live": None},
    ]


def test_hubs_publish_spark_window_in_rest_and_sse(monkeypatch: pytest.MonkeyPatch) -> None:
    window_end = (datetime.now(UTC) - timedelta(minutes=17)).astimezone(timezone(timedelta(hours=2)))

    async def latest_hubs(_: Realtime, hub_ids: list[str]) -> dict[str, HubWindow]:
        assert hub_ids == ["H1"]
        return {"H1": HubWindow(hub_id="H1", occupied=210, capacity=333, saturated=True, window_end=window_end)}

    monkeypatch.setattr(Realtime, "latest_hubs", latest_hubs)
    with dashboard_client(Sources()) as client:
        rest = client.get("/v1/dashboard/hubs", headers=ANALYST).json()
        frame = event(client)
    assert rest["live_stale_after_seconds"] == 960
    assert all(alert["kind"] != "hub_saturation" for alert in frame["alerts"])
    for row in (rest["items"][0], frame["hubs"][0]):
        assert (row["capacity"], row["held"], row["fill_percent"], row["status"]) == (2000, 1599, 80, "SATURATED")
        live = row["live"]
        assert live["age_seconds"] == pytest.approx(1020, abs=5)
        assert {k: v for k, v in live.items() if k != "age_seconds"} == {
            "occupied": 210, "capacity": 333, "occupancy_percent": 63.1, "saturated": True,
            "window_end": window_end.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        }


@pytest.mark.parametrize("unavailable", [False, True])
def test_hubs_return_null_live_when_no_window_is_available(
    unavailable: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def latest_hubs(_: Realtime, hub_ids: list[str]) -> dict[str, HubWindow]:
        if unavailable:
            raise SourceUnavailable("realtime")
        return {}

    monkeypatch.setattr(Realtime, "latest_hubs", latest_hubs)
    with dashboard_client(Sources()) as client:
        response = client.get("/v1/dashboard/hubs", headers=ANALYST)
        assert response.status_code == 200
        assert response.json()["items"][0]["live"] is None
        assert event(client)["hubs"][0]["live"] is None


@pytest.mark.parametrize("old_window", [False, True])
def test_hub_alert_uses_live_percentage_and_dashboard_threshold(
    old_window: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    window_end = datetime.now(UTC) - timedelta(minutes=17 if old_window else 0)

    async def latest_hubs(_: Realtime, hub_ids: list[str]) -> dict[str, HubWindow]:
        return {"H1": HubWindow(hub_id="H1", occupied=250, capacity=300, saturated=False, window_end=window_end)}

    monkeypatch.setattr(Realtime, "latest_hubs", latest_hubs)
    sources = Sources()
    sources.hub_held = 0
    with dashboard_client(sources) as client:
        overview = client.get("/v1/dashboard/overview", headers=ANALYST).json()
        frame = event(client)
    assert overview["saturated_hubs"] == 0
    message = "Hub H1 saturé (83.3 %)"
    if old_window:
        message += " · mesure ancienne"
    for alerts in (overview["alerts"], frame["alerts"]):
        assert [alert["message"] for alert in alerts if alert["kind"] == "hub_saturation"] == [message]


def test_stock_pages_and_shares_cache(dashboard: tuple[TestClient, Sources]) -> None:
    client, sources = dashboard
    body = client.get("/v1/dashboard/stock", headers=ANALYST).json()
    assert body["total"] == len(body["items"]) == 101
    assert body["items"][-1]["sku"] == "OK-98"
    assert sources.calls["/v1/inventory"] == 2
    sources.stock[0]["available"] = 4
    sources.now = 4
    assert client.get("/v1/dashboard/stock", headers=ANALYST).json()["items"][0]["available"] == 0
    sources.now = 5
    assert client.get("/v1/dashboard/stock", headers=ANALYST).json()["items"][0]["available"] == 4
    assert sources.calls["/v1/inventory"] == 4


def test_stock_uses_sku_when_catalog_is_unavailable(dashboard: tuple[TestClient, Sources]) -> None:
    client, sources = dashboard
    available = client.get("/v1/dashboard/stock", headers=ANALYST)
    assert available.json()["items"][1]["title"] == "Cahier"

    sources.catalog_down = True
    sources.stock[1]["available"] = 9
    sources.now = 5
    response = client.get("/v1/dashboard/stock", headers=ANALYST)

    assert response.status_code == 200
    assert response.json()["items"][1] == {"sku": "LIMIT", "title": "LIMIT", "available": 9, "reserved": 0}


def test_orders_pseudonymize_customer_and_combine_statuses(dashboard: tuple[TestClient, Sources]) -> None:
    client, _ = dashboard
    response = client.get("/v1/dashboard/orders", headers=ANALYST)
    body = response.json()
    assert body["total"] == 3
    assert [row["status_label"] for row in body["items"]] == ["En transit", "Paiement en échec"]
    expected = hmac.new(TEST_KEY.encode(), b"client-prive", hashlib.sha256).hexdigest()[:12]
    assert {row["customer_ref"] for row in body["items"]} == {expected}
    assert "client-prive" not in response.text and "customer_id" not in response.text


def test_order_source_without_customer_id_returns_generic_503(
    dashboard: tuple[TestClient, Sources], caplog: pytest.LogCaptureFixture,
) -> None:
    client, sources = dashboard
    sources.missing_customer = True
    response = client.get("/v1/dashboard/orders", headers=ANALYST)
    assert response.status_code == 503
    assert response.json()["code"] == "SOURCE_UNAVAILABLE"
    assert response.json()["message"] == "Source indisponible"
    assert "customer_id" not in response.text and "client-prive" not in response.text
    assert any(record.name == "market_dashboard_api.main" and "order" in record.getMessage()
               for record in caplog.records)


def test_orders_return_lines_with_stored_prices_and_batched_titles(dashboard: tuple[TestClient, Sources]) -> None:
    client, sources = dashboard
    before = sources.calls["/v1/catalog/prices"]
    response = client.get("/v1/dashboard/orders", headers=ANALYST)
    assert response.status_code == 200
    assert sources.calls["/v1/catalog/prices"] == before + 1
    first, second = response.json()["items"]
    assert first["items_count"] == 4 and second["items_count"] == 2
    assert first["lines"] == [
        {"sku": "LIMIT", "title": "Cahier", "quantity": 3, "unit_price_gbp": "4.00"},
        {"sku": "LEGACY", "title": "LEGACY", "quantity": 1, "unit_price_gbp": None},
    ]
    assert second["lines"] == [{"sku": "LIMIT", "title": "Cahier", "quantity": 2, "unit_price_gbp": "3.50"}]


def test_orders_use_sku_when_catalog_is_unavailable(dashboard: tuple[TestClient, Sources]) -> None:
    client, sources = dashboard
    sources.catalog_down = True
    response = client.get("/v1/dashboard/orders", headers=ANALYST)
    assert response.status_code == 200
    assert response.json()["items"][0]["lines"][0] == {
        "sku": "LIMIT", "title": "LIMIT", "quantity": 3, "unit_price_gbp": "4.00",
    }


def test_sse_once_closes_with_live_data_and_age_without_spark(dashboard: tuple[TestClient, Sources]) -> None:
    client, _ = dashboard
    body = event(client)
    assert body["data_age_seconds"] == 0
    assert body["stale_after_seconds"] == 15
    assert body["hubs"][0]["hub_id"] == "H1"
    assert body["delays"][0]["delay_minutes"] == 90
    assert body["stream"] == {"kafka_lag": None, "input_rows_per_second": None, "age_seconds": None}


def test_sse_age_grows_when_delivery_stops_responding(dashboard: tuple[TestClient, Sources]) -> None:
    client, sources = dashboard
    before = event(client)
    assert before["data_age_seconds"] == 0
    sources.now = 20
    sources.delivery_down = True
    overview = client.get("/v1/dashboard/overview", headers=ANALYST)
    assert overview.status_code == 200
    assert overview.json()["data_age_seconds"] == 20
    body = event(client)
    assert body["data_age_seconds"] > body["stale_after_seconds"]
    assert body["hubs"][0]["hub_id"] == "H1"
    assert body["alerts"] == before["alerts"]


@pytest.mark.anyio
async def test_polling_recovers_after_unexpected_source_error(caplog: pytest.LogCaptureFixture) -> None:
    sources = Sources()
    retry_started = asyncio.Event()
    allow_retry = asyncio.Event()
    recovery_finished = asyncio.Event()
    other_reader_progressed = asyncio.Event()

    async def transport(url: str, headers: dict[str, str]) -> tuple[int, bytes]:
        status, body = await sources.get(url, headers)
        path = urlsplit(url).path
        if path == "/v1/hubs":
            match sources.calls[path]:
                case 2:
                    raise RuntimeError("client-prive")
                case 3:
                    retry_started.set()
                    await allow_retry.wait()
                    body = body.replace(b'"held": 1599', b'"held": 1650')
                case 4:
                    recovery_finished.set()
                    await asyncio.Future()
        if path == "/v1/orders/summary" and sources.calls[path] == 2:
            other_reader_progressed.set()
        return status, body

    settings = Settings.model_validate({
        "pseudonymization_key": TEST_KEY,
        "shipment_delay_minutes": 90,
        "dashboard_poll_seconds": 0.02,
    })
    dashboard = Dashboard(settings, transport, Realtime(None), asyncio.get_running_loop().time)
    async with asyncio.timeout(2), asyncio.TaskGroup() as group:
        polling = group.create_task(dashboard.poll())
        await retry_started.wait()
        await other_reader_progressed.wait()
        cached = dashboard.stream_event()
        assert cached.hubs[0].held == 1599
        assert cached.data_age_seconds > 0
        allow_retry.set()
        await recovery_finished.wait()
        assert dashboard.stream_event().hubs[0].held == 1650
        assert not polling.done()
        polling.cancel()

    assert "RuntimeError" in caplog.text
    assert "client-prive" not in caplog.text


def test_sse_repeats_until_disconnect(
    dashboard: tuple[TestClient, Sources], monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, sources = dashboard
    event(client)
    calls = sources.calls.copy()

    async def stream_until_disconnect() -> tuple[list[bytes], list[float]]:
        first_frame = asyncio.Event()
        stopped = asyncio.Event()
        frames: list[bytes] = []
        intervals: list[float] = []

        async def pause(seconds: float) -> None:
            intervals.append(seconds)
            if len(intervals) == 1:
                await first_frame.wait()
            else:
                await asyncio.Future()

        monkeypatch.setattr(routes, "sleep", pause)

        async def receive() -> dict:
            await stopped.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            if message["type"] == "http.response.body" and message.get("body", b"").startswith(b"data: "):
                frames.append(message["body"])
                first_frame.set()
                if len(frames) == 2:
                    stopped.set()

        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
            "scheme": "http", "http_version": "1.1", "method": "GET",
            "path": "/v1/dashboard/stream", "query_string": b"", "state": {},
            "headers": [(name.lower().encode(), value.encode()) for name, value in ANALYST.items()],
        }
        async with asyncio.timeout(2):
            await client.app(scope, receive, send)
        return frames, intervals

    assert client.portal is not None
    frames, intervals = client.portal.call(stream_until_disconnect)
    assert len(frames) == 2
    assert intervals and all(interval == 0.02 for interval in intervals)
    assert sources.calls == calls


def test_sse_closes_at_configured_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DASHBOARD_SSE_MAX_SECONDS", "0.1")
    sources = Sources()
    settings = Settings.model_validate({
        "pseudonymization_key": TEST_KEY,
        "shipment_delay_minutes": 90,
        "dashboard_sse_interval_seconds": 10,
    })
    app = create_app(settings=settings, request_http=sources.get, clock=sources.clock)

    async def read_stream() -> httpx.Response:
        async with (
            asyncio.timeout(0.5),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http,
        ):
            return await http.get("/v1/dashboard/stream", headers=ANALYST)

    with TestClient(app) as client:
        event(client)
        assert client.portal is not None
        response = client.portal.call(read_stream)

    assert response.status_code == 200
    assert response.text.count("data: ") == 1


def test_dashboard_roles_and_anonymous_matrix(dashboard: tuple[TestClient, Sources]) -> None:
    client, _ = dashboard
    manager = {"X-User-Id": "vendeuse", "X-User-Role": "seller"}
    for path in ("overview", "orders", "hubs", "shipments/delays", "stock", "services", "access", "stream?once=1"):
        url = f"/v1/dashboard/{path}"
        assert client.get(url, headers={"X-User-Role": "admin"}).status_code == 401
        assert client.get(url, headers=manager).status_code == (200 if path == "overview" else 403)
        assert client.get(url, headers={"X-User-Id": "client", "X-User-Role": "customer"}).status_code == 403
    assert client.get("/v1/dashboard/access", headers=ANALYST).status_code == 403
    assert client.get("/v1/dashboard/orders?limit=51", headers=manager).status_code == 403
    assert client.get("/v1/dashboard/orders?limit=51", headers=ANALYST).status_code == 422
    matrix = client.get("/v1/dashboard/access", headers=ADMIN).json()
    rules = {row["action"]: row["allowed"] for row in matrix["rows"]}
    assert "anonyme" in matrix["roles"]
    assert rules["catalog.read"]["anonyme"] and not rules["dashboard.overview"]["anonyme"]


def test_temporary_outage_retries_and_persistent_outage_opens_circuit(dashboard: tuple[TestClient, Sources]) -> None:
    client, sources = dashboard
    event(client)
    initial = sources.calls["/v1/orders/summary"]
    sources.order_failures = 1
    assert client.get("/v1/dashboard/overview", headers=ANALYST).status_code == 200
    assert sources.calls["/v1/orders/summary"] == initial + 2
    sources.order_failures = 6
    assert client.get("/v1/dashboard/overview", headers=ANALYST).status_code == 200
    assert sources.calls["/v1/orders/summary"] == initial + 5
    assert client.get("/v1/dashboard/overview", headers=ANALYST).status_code == 200
    assert sources.calls["/v1/orders/summary"] == initial + 5


def test_services_report_real_health(dashboard: tuple[TestClient, Sources]) -> None:
    client, _ = dashboard
    response = client.get("/v1/dashboard/services", headers=ANALYST)
    services = {item["name"]: item for item in response.json()["items"]}
    assert set(services) == {"auth", "catalog", "order", "inventory", "delivery"}
    assert services["auth"]["status"] == "degraded" and services["auth"]["latency_ms"] >= 0
    assert services["order"]["status"] == "ok" and services["order"]["latency_ms"] >= 0
    assert services["delivery"]["status"] == "down" and services["delivery"]["latency_ms"] is None


def test_services_reuse_probes_until_configured_cache_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DASHBOARD_SERVICES_CACHE_SECONDS", "2")
    sources = Sources()
    with dashboard_client(sources) as client:
        first = client.get("/v1/dashboard/services", headers=ANALYST)
        assert first.status_code == 200
        assert sources.calls["/readyz:order"] == 1

        sources.now = 1.99
        cached = client.get("/v1/dashboard/services", headers=ADMIN)
        assert cached.status_code == 200
        assert cached.json() == first.json()
        assert sources.calls["/readyz:order"] == 1

        sources.now = 2
        refreshed = client.get("/v1/dashboard/services", headers=ANALYST)
        assert refreshed.status_code == 200
        assert sources.calls["/readyz:order"] == 2


@pytest.mark.parametrize("key", ["", TEST_KEY[:-1], "change-me" + TEST_KEY])
def test_invalid_key_prevents_startup(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    monkeypatch.setenv("PSEUDONYMIZATION_KEY", key)
    with pytest.raises(ValueError, match="PSEUDONYMIZATION_KEY") as error, TestClient(create_app()):
        pytest.fail("le service a démarré avec une clé invalide")
    if key:
        assert key not in str(error.value)


def test_openapi_export_matches_application() -> None:
    path = Path(__file__).resolve().parents[3] / "contracts/openapi/dashboard.json"
    exported = json.loads(path.read_text(encoding="utf-8"))
    assert exported == app.openapi()
    routes = {
        "/v1/dashboard/overview", "/v1/dashboard/orders", "/v1/dashboard/hubs",
        "/v1/dashboard/shipments/delays", "/v1/dashboard/stock", "/v1/dashboard/services",
        "/v1/dashboard/access", "/v1/dashboard/stream", "/v1/dashboard/metrics",
    }
    assert exported["paths"].keys() - {"/healthz", "/readyz"} == routes
    stream_responses = exported["paths"]["/v1/dashboard/stream"]["get"]["responses"]
    event_schema = stream_responses["200"]["content"]["text/event-stream"]["itemSchema"]
    assert event_schema["properties"]["data"]["contentSchema"] == {"$ref": "#/components/schemas/StreamEvent"}
    assert set(stream_responses["403"]["content"]) == {"application/json"}
