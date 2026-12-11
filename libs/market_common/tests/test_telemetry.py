"""Câblage des traces et journaux HTTP par l'API partagée."""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterator
from threading import Event
from unittest.mock import AsyncMock, Mock

import httpcore
import httpx
import pytest
import sqlalchemy
import sqlalchemy.ext.asyncio
from asyncpg import Connection  # type: ignore[import-untyped]
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from market_common import (
    configure_logging,
    configure_telemetry,
    get_metrics_registry,
    get_trace_id,
    health_router,
    instrument_engine,
)
from market_common.resilience import Bulkhead, BulkheadFullError, CircuitBreaker, RetryPolicy, call_resilient
from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind
from prometheus_client import Counter
from prometheus_client.parser import text_string_to_metric_families
from requests.exceptions import ConnectionError
from sqlalchemy.dialects.sqlite.pysqlite import SQLiteDialect_pysqlite
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
TRACE_HEADERS = {"traceparent": f"00-{TRACE_ID}-00f067aa0ba902b7-01"}


@pytest.fixture(autouse=True)
def isolate_logging_and_export_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        monkeypatch.setattr(logger, "handlers", logger.handlers[:])
        monkeypatch.setattr(logger, "propagate", logger.propagate)
        monkeypatch.setattr(logger, "disabled", logger.disabled)
    monkeypatch.setattr(logging.getLogger("httpx"), "disabled", True)
    for name in ("opentelemetry.exporter.otlp.proto.http.trace_exporter", "opentelemetry.sdk._shared_internal"):
        logger = logging.getLogger(name)
        monkeypatch.setattr(logger, "disabled", logger.disabled)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", raising=False)
    asyncpg = AsyncPGInstrumentor()  # type: ignore[no-untyped-call]
    instrumentors = (HTTPXClientInstrumentor(), SQLAlchemyInstrumentor(), asyncpg)
    for item in instrumentors:
        # Une application de service importée à la collecte a pu instrumenter le client avec son propre fournisseur :
        # repartir d'un état neuf pour que le test lise ses propres spans.
        if item.is_instrumented_by_opentelemetry:
            item.uninstrument()
    newly_instrumented = list(instrumentors)
    yield
    for item in newly_instrumented:
        if item.is_instrumented_by_opentelemetry:
            item.uninstrument()
    root.handlers = handlers
    root.setLevel(level)


def test_request_logs_template_and_incoming_trace_once(capsys: pytest.CaptureFixture[str]) -> None:
    router = APIRouter()

    @router.post("/orders/{order_id}", status_code=201)
    async def create_order(order_id: str) -> dict[str, str | None]:
        return {"trace_id": get_trace_id()}

    app = FastAPI()
    app.include_router(router, prefix="/v1")
    configure_logging("order")
    provider = configure_telemetry(app, "order")
    configure_telemetry(app, "order")
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    response = TestClient(app).post("/v1/orders/private-id?token=private", headers=TRACE_HEADERS)

    assert response.status_code == 201
    assert response.json() == {"trace_id": TRACE_ID}
    output = capsys.readouterr().out
    [line] = output.splitlines()
    event = json.loads(line)
    assert (event["method"], event["route"], event["status"]) == ("POST", "/v1/orders/{order_id}", 201)
    assert event["service"] == "order"
    assert event["trace_id"] == TRACE_ID
    assert event["duration_ms"] >= 0
    assert "private" not in line
    [server_span] = [span for span in exporter.get_finished_spans() if span.kind == SpanKind.SERVER]
    assert server_span.resource.attributes["service.name"] == "order"
    assert server_span.context is not None
    assert server_span.context.trace_id == int(TRACE_ID, 16)


def test_probe_paths_skip_request_logs_and_spans(capsys: pytest.CaptureFixture[str]) -> None:
    app = FastAPI()
    app.include_router(health_router())
    configure_logging("catalog")
    provider = configure_telemetry(app, "catalog")
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    client = TestClient(app)

    assert client.get("/healthz?probe=1", headers=TRACE_HEADERS).status_code == 200
    client.get("/metrics?probe=1", headers=TRACE_HEADERS)

    assert capsys.readouterr().out == ""
    assert not exporter.get_finished_spans()


def _sample(text: str, name: str, **labels: str) -> float | None:
    return next(
        (
            sample.value
            for family in text_string_to_metric_families(text)
            for sample in family.samples
            if sample.name == name and sample.labels == labels
        ),
        None,
    )


def test_metrics_endpoint_is_public_and_probes_are_excluded() -> None:
    async def require_auth() -> None:
        raise HTTPException(status_code=401)

    app = FastAPI(dependencies=[Depends(require_auth)])
    app.include_router(health_router())
    assert configure_telemetry(app, "order") is configure_telemetry(app, "order")
    Counter("market_test_total", "Métrique métier.", registry=get_metrics_registry(app)).inc()
    client = TestClient(app)

    assert "/metrics" not in client.get("/openapi.json").json()["paths"]
    assert client.get("/healthz?probe=1").status_code == 401
    response = client.get("/metrics?probe=1")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert _sample(response.text, "market_http_requests_in_flight", service="order") == 0
    assert _sample(response.text, "market_test_total") == 1
    families = list(text_string_to_metric_families(client.get("/metrics").text))
    assert all(family.name.startswith("market_") for family in families)
    routes = {sample.labels["route"] for family in families for sample in family.samples if "route" in sample.labels}
    assert routes == {"/openapi.json"}


def test_http_metrics_bound_route_and_method_cardinality() -> None:
    router = APIRouter()

    @router.get("/orders/{order_id}")
    async def get_order(order_id: str) -> str:
        return order_id

    app = FastAPI()
    app.include_router(router, prefix="/v1")
    configure_telemetry(app, "order")
    client = TestClient(app)
    for order_id in range(10):
        assert client.get(f"/v1/orders/private-{order_id}?token=private").status_code == 200
        assert client.get(f"/missing/private-{order_id}").status_code == 404
        assert client.request(f"CUSTOM{order_id}", "/missing").status_code == 404
    text = client.get("/metrics").text

    for method, route, status in (
        ("GET", "/v1/orders/{order_id}", "200"),
        ("GET", "unmatched", "404"),
        ("OTHER", "unmatched", "404"),
    ):
        labels = {"service": "order", "method": method, "route": route}
        assert _sample(text, "market_http_requests_total", **labels, status=status) == 10
        assert _sample(text, "market_http_request_duration_seconds_count", **labels) == 10
        assert _sample(text, "market_http_request_duration_seconds_bucket", **labels, le="1.0") is not None
    assert "private" not in text
    assert "CUSTOM" not in text

    other_app = FastAPI()
    configure_telemetry(other_app, "order")
    other_text = TestClient(other_app).get("/metrics").text
    assert _sample(
        other_text, "market_http_requests_total", service="order", method="GET",
        route="/v1/orders/{order_id}", status="200",
    ) is None


def test_in_flight_gauge_releases_failed_request() -> None:
    async def check() -> None:
        app = FastAPI()
        started = asyncio.Event()
        release = asyncio.Event()

        @app.get("/fail")
        async def fail() -> None:
            started.set()
            await release.wait()
            raise RuntimeError("échec de la requête")

        configure_telemetry(app, "order")
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            request = asyncio.create_task(client.get("/fail"))
            try:
                await asyncio.wait_for(started.wait(), timeout=1)
                text = (await client.get("/metrics")).text
                assert _sample(text, "market_http_requests_in_flight", service="order") == 1
            finally:
                release.set()
                response = await request
            assert response.status_code == 500
            text = (await client.get("/metrics")).text
            assert _sample(text, "market_http_requests_in_flight", service="order") == 0
            assert _sample(
                text, "market_http_requests_total", service="order", method="GET", route="/fail", status="500",
            ) == 1

    asyncio.run(check())


def test_breaker_gauge_reads_live_state_for_existing_and_new_breakers() -> None:
    now = 100.0
    before = CircuitBreaker(
        "payment", failure_threshold=1, reset_timeout_seconds=5, failure_types=(ConnectionError,), clock=lambda: now,
    )
    app = FastAPI()
    configure_telemetry(app, "order")
    after = CircuitBreaker("inventory", failure_threshold=1, reset_timeout_seconds=5, failure_types=(ConnectionError,))
    client = TestClient(app)

    def state(breaker: CircuitBreaker) -> float | None:
        return _sample(
            client.get("/metrics").text, "market_circuit_breaker_state", service="order", target=breaker.name,
        )

    assert state(before) == 0
    assert state(after) == 0
    with pytest.raises(ConnectionError):
        asyncio.run(before.call(AsyncMock(side_effect=ConnectionError)))
    assert state(before) == 1
    now += 5
    assert state(before) == 2
    asyncio.run(before.call(AsyncMock(return_value="ok")))
    assert state(before) == 0


def test_retry_metric_counts_only_replays_for_breaker_target() -> None:
    app = FastAPI()
    configure_telemetry(app, "order")
    breaker = CircuitBreaker("payment", failure_threshold=10, reset_timeout_seconds=5, failure_types=(ConnectionError,))
    retry = RetryPolicy(retry_on=(ConnectionError,), attempts=3, sleep=AsyncMock())
    bulkhead = Bulkhead("payment-pool", max_concurrent=1)
    down = AsyncMock(side_effect=ConnectionError)

    async def check() -> None:
        for idempotent in (True, False):
            with pytest.raises(ConnectionError):
                await call_resilient(
                    down, idempotent=idempotent, timeout_seconds=1, retry=retry, breaker=breaker, bulkhead=bulkhead,
                )
        with pytest.raises(ConnectionError):
            await retry.call(down, idempotent=True, target="inventory")

    asyncio.run(check())
    assert down.await_count == 7
    text = TestClient(app).get("/metrics").text
    assert _sample(text, "market_retry_attempts_total", service="order", target="payment") == 2
    assert _sample(text, "market_retry_attempts_total", service="order", target="inventory") == 2


def test_bulkhead_metric_counts_only_rejections_for_bulkhead_target() -> None:
    app = FastAPI()
    configure_telemetry(app, "order")
    bulkhead = Bulkhead("payment-pool", max_concurrent=1)

    async def check() -> None:
        started = asyncio.Event()
        release = asyncio.Event()
        refused = AsyncMock()

        async def hold_slot() -> None:
            started.set()
            await release.wait()

        holder = asyncio.create_task(bulkhead.call(hold_slot))
        try:
            await asyncio.wait_for(started.wait(), timeout=1)
            with pytest.raises(BulkheadFullError):
                await bulkhead.call(refused)
        finally:
            release.set()
            await holder
        refused.assert_not_awaited()

    asyncio.run(check())
    text = TestClient(app).get("/metrics").text
    assert _sample(text, "market_bulkhead_rejections_total", service="order", target="payment-pool") == 1


def test_client_operations_join_server_trace(monkeypatch: pytest.MonkeyPatch) -> None:
    outgoing_trace_headers: list[bytes] = []

    async def upstream(pool: httpcore.AsyncConnectionPool, request: httpcore.Request) -> httpcore.Response:
        outgoing_trace_headers.extend(value for key, value in request.headers if key.lower() == b"traceparent")
        return httpcore.Response(200, content=b"ok")

    monkeypatch.setattr(httpcore.AsyncConnectionPool, "handle_async_request", upstream)
    app = FastAPI()

    @app.get("/realtime")
    async def realtime() -> int:
        engine = sqlalchemy.create_engine("sqlite://")
        try:
            with engine.connect() as connection:
                assert connection.execute(sqlalchemy.text("SELECT 1")).scalar_one() == 1
        finally:
            engine.dispose()
        async with httpx.AsyncClient() as client:
            response = await client.get("http://upstream.test/stock")
        return response.status_code

    provider = configure_telemetry(app, "dashboard_api")
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    assert TestClient(app).get("/realtime", headers=TRACE_HEADERS).json() == 200

    [outgoing_trace_header] = outgoing_trace_headers
    assert outgoing_trace_header.decode().split("-")[1] == TRACE_ID
    spans = exporter.get_finished_spans()
    [server] = [span for span in spans if span.kind == SpanKind.SERVER]
    client_spans = [span for span in spans if span.kind == SpanKind.CLIENT]
    assert any(span.name == "GET" for span in client_spans)
    assert any(span.name.startswith("SELECT") for span in client_spans)
    assert server.context is not None
    assert all(span.parent == server.context for span in client_spans)


@pytest.mark.parametrize("use_module_factory", [False, True])
def test_instrument_engine_traces_query_once(
    monkeypatch: pytest.MonkeyPatch, use_module_factory: bool
) -> None:
    # SQLite local permet d'exécuter la requête via AsyncEngine sans pilote supplémentaire.
    monkeypatch.setattr(SQLiteDialect_pysqlite, "is_async", True)
    provider = configure_telemetry(FastAPI(), "auth")
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    factory = sqlalchemy.ext.asyncio.create_async_engine if use_module_factory else create_async_engine

    async def query() -> None:
        engine = factory("sqlite://", poolclass=NullPool)
        try:
            instrument_engine(engine, tracer_provider=provider)
            instrument_engine(engine, tracer_provider=provider)
            async with engine.connect() as connection:
                result = await connection.run_sync(lambda conn: conn.execute(sqlalchemy.text("SELECT 1")).scalar_one())
                assert result == 1
        finally:
            await engine.dispose()

    asyncio.run(query())

    [span] = [span for span in exporter.get_finished_spans() if span.name.startswith("SELECT")]
    assert span.kind == SpanKind.CLIENT
    assert span.resource.attributes["service.name"] == "auth"


def test_asyncpg_query_joins_server_trace() -> None:
    app = FastAPI()
    protocol = Mock(is_connected=Mock(return_value=True), query=AsyncMock(return_value="SELECT 1"))

    @app.get("/query")
    async def query() -> str:
        # La connexion exécute la méthode asyncpg réelle sur un protocole sans réseau.
        connection = Connection.__new__(Connection)
        connection._aborted = False
        connection._protocol = protocol
        connection._query_loggers = set()
        try:
            result: str = await connection.execute("SELECT 1")
            return result
        finally:
            connection._aborted = True

    provider = configure_telemetry(app, "delivery")
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    assert TestClient(app).get("/query", headers=TRACE_HEADERS).json() == "SELECT 1"

    spans = exporter.get_finished_spans()
    [server] = [span for span in spans if span.kind == SpanKind.SERVER]
    [client] = [span for span in spans if span.kind == SpanKind.CLIENT]
    assert client.name == "SELECT"
    assert server.context is not None
    assert client.parent == server.context


@pytest.mark.parametrize(
    ("path", "route", "status"),
    [("/unknown/private", "unmatched", 404), ("/fail/private", "/fail/{item_id}", 500)],
)
def test_request_errors_keep_status_and_trace(
    path: str, route: str, status: int, capsys: pytest.CaptureFixture[str]
) -> None:
    app = FastAPI()

    @app.get("/fail/{item_id}")
    async def fail(item_id: str) -> None:
        raise RuntimeError("échec de la requête")

    configure_logging("payment")
    configure_telemetry(app, "payment")

    assert TestClient(app, raise_server_exceptions=False).get(path, headers=TRACE_HEADERS).status_code == status

    [line] = capsys.readouterr().out.splitlines()
    event = json.loads(line)
    assert (event["route"], event["status"], event["trace_id"]) == (route, status, TRACE_ID)


def test_failed_route_lookup_preserves_response_and_original_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    app = FastAPI()
    original_error = RuntimeError("échec de la requête")

    @app.get("/orders/{order_id}")
    async def get_order(order_id: str) -> str:
        if order_id == "fail":
            raise original_error
        return order_id

    def broken_lookup(routes: object) -> None:
        raise ValueError("recherche de route indisponible")

    monkeypatch.setattr("market_common.telemetry.iter_route_contexts", broken_lookup)
    configure_logging("order")
    configure_telemetry(app, "order")
    client = TestClient(app)

    response = client.get("/orders/private", headers=TRACE_HEADERS)
    assert response.status_code == 200
    assert response.json() == "private"
    with pytest.raises(RuntimeError) as error:
        client.get("/orders/fail", headers=TRACE_HEADERS)
    assert error.value is original_error

    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(event["route"], event["status"]) for event in events] == [("unmatched", 200), ("unmatched", 500)]


def test_unreachable_collector_leaves_requests_working_without_export_logs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    export_attempted = Event()
    destinations: list[tuple[str, str | None]] = []
    endpoint = "http://127.0.0.1:4318"

    def refuse_connection(session: object, *, url: str, **kwargs: object) -> None:
        destinations.append((url, get_trace_id()))
        export_attempted.set()
        raise ConnectionError("collecteur injoignable")

    monkeypatch.setattr("requests.Session.request", refuse_connection)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", endpoint)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TIMEOUT", "0.1")
    monkeypatch.setenv("OTEL_BSP_SCHEDULE_DELAY", "10")
    app = FastAPI()
    app.include_router(health_router())
    configure_logging("inventory")
    provider = configure_telemetry(app, "inventory")

    assert TestClient(app).get("/readyz", headers=TRACE_HEADERS).status_code == 200
    assert export_attempted.wait(timeout=5)
    assert provider.force_flush()

    assert set(destinations) == {(f"{endpoint}/v1/traces", None)}
    [line] = capsys.readouterr().out.splitlines()
    assert json.loads(line)["trace_id"] == TRACE_ID
    assert not [record for record in caplog.records if record.name.startswith("opentelemetry.")]


def test_spans_never_carry_the_query_string(monkeypatch: pytest.MonkeyPatch) -> None:
    async def upstream(pool: httpcore.AsyncConnectionPool, request: httpcore.Request) -> httpcore.Response:
        return httpcore.Response(200, content=b"ok")

    monkeypatch.setattr(httpcore.AsyncConnectionPool, "handle_async_request", upstream)
    app = FastAPI()

    @app.get("/orders/{order_id}")
    async def read_order(order_id: str) -> int:
        async with httpx.AsyncClient() as client:
            return (await client.get("http://upstream.test/stock?secret=private")).status_code

    provider = configure_telemetry(app, "order")
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    assert TestClient(app).get("/orders/o-1?token=private").json() == 200

    spans = exporter.get_finished_spans()
    assert {span.kind for span in spans} >= {SpanKind.SERVER, SpanKind.CLIENT}
    for span in spans:
        for key, value in (span.attributes or {}).items():
            assert "private" not in str(value), f"{span.name} : {key}={value}"
    [server] = [span for span in spans if span.kind == SpanKind.SERVER]
    assert (server.attributes or {})["http.route"] == "/orders/{order_id}"


def test_http_client_libraries_do_not_log_full_urls(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("order")
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING
