"""Traces OpenTelemetry, journal d'accès et métriques partagés par les services."""
from __future__ import annotations

import logging
from collections.abc import Iterator
from functools import cache
from importlib.metadata import version
from importlib.util import find_spec
from os import getenv
from threading import Lock
from time import perf_counter
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.metrics import get_meter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span, get_tracer
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Match
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from market_common.logging import configure_uvicorn_logging
from market_common.resilience import CircuitState, _live_circuit_breakers, _observe_resilience, _ResilienceEvent

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

_lock = Lock()
_request_logger = logging.getLogger("market_common.http")
_excluded_paths = ("/metrics", "/healthz")
_excluded_urls = ",".join(rf"^https?://[^/]+{path}$" for path in _excluded_paths)
_http_methods = frozenset({"GET", "HEAD", "POST", "PUT", "DELETE", "CONNECT", "OPTIONS", "TRACE", "PATCH"})
_breaker_states = {CircuitState.CLOSED: 0, CircuitState.OPEN: 1, CircuitState.HALF_OPEN: 2}


@cache
def _tracer_provider(service_name: str) -> TracerProvider:
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    if getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        # L'export est facultatif : le worker peut perdre des lots pendant une panne du collecteur.
        logging.getLogger(OTLPSpanExporter.__module__).disabled = True
        logging.getLogger("opentelemetry.sdk._shared_internal").disabled = True
        configured_timeout = getenv("OTEL_EXPORTER_OTLP_TRACES_TIMEOUT") or getenv("OTEL_EXPORTER_OTLP_TIMEOUT")
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(timeout=None if configured_timeout else 1.0)))
    return provider


def _without_query(url: str) -> str:
    return url.split("?", 1)[0]


def _strip_server_query(span: Span | None, scope: dict[str, Any]) -> None:
    """Retire la chaîne de requête des attributs d'URL du span serveur : le chemin reste (il sert à retrouver une
    commande dans Jaeger), mais une requête peut porter une valeur privée."""
    if span is None or not span.is_recording():
        return
    for key in ("http.url", "http.target", "url.full", "url.query"):
        value = getattr(span, "attributes", {}).get(key)
        if isinstance(value, str) and "?" in value:
            span.set_attribute(key, _without_query(value))


def _strip_client_query(span: Span, request: Any) -> None:
    """Même règle pour les appels sortants httpx."""
    if span is None or not span.is_recording():
        return
    url = str(getattr(request, "url", "") or "")
    if "?" in url:
        span.set_attribute("http.url", _without_query(url))
        span.set_attribute("url.full", _without_query(url))


async def _strip_client_query_async(span: Span, request: Any) -> None:
    _strip_client_query(span, request)


def _instrument_clients(provider: TracerProvider) -> None:
    # Les clients dépendent du service et peuvent être absents de son image.
    if find_spec("httpx") is not None:
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

        httpx = HTTPXClientInstrumentor()
        if not httpx.is_instrumented_by_opentelemetry:
            httpx.instrument(
                tracer_provider=provider, request_hook=_strip_client_query, async_request_hook=_strip_client_query_async
            )
    if find_spec("sqlalchemy") is not None:
        from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

        sqlalchemy = SQLAlchemyInstrumentor()
        if not sqlalchemy.is_instrumented_by_opentelemetry:
            # La plage déclarée s'arrête à 2.0. Contournement limité à 2.1.x,
            # à réexaminer à la prochaine montée de version de SQLAlchemy.
            sqlalchemy.instrument(tracer_provider=provider, skip_dep_check=version("sqlalchemy").startswith("2.1."))
    if find_spec("asyncpg") is not None:
        from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor

        asyncpg = AsyncPGInstrumentor()  # type: ignore[no-untyped-call]
        if not asyncpg.is_instrumented_by_opentelemetry:
            asyncpg.instrument(tracer_provider=provider)


def instrument_engine(engine: AsyncEngine, *, tracer_provider: TracerProvider) -> None:
    """Instrumente un moteur existant avec le fournisseur renvoyé par `configure_telemetry`.

    Appeler sur chaque moteur asynchrone créé, avant sa première utilisation.
    """
    from opentelemetry.instrumentation.sqlalchemy.engine import EngineTracer, _after_cur_exec
    from opentelemetry.instrumentation.sqlalchemy.version import __version__
    from opentelemetry.semconv.metrics import MetricInstruments
    from sqlalchemy import event

    with _lock:
        sync_engine = engine.sync_engine
        # Le constructeur global peut avoir déjà installé les écouteurs d'EngineTracer.
        if event.contains(sync_engine, "after_cursor_execute", _after_cur_exec):
            return
        scope_name = "opentelemetry.instrumentation.sqlalchemy"
        tracer = get_tracer(scope_name, __version__, tracer_provider)
        meter = get_meter(scope_name, __version__)
        connections_usage = meter.create_up_down_counter(MetricInstruments.DB_CLIENT_CONNECTIONS_USAGE, "connections")
        EngineTracer(tracer, sync_engine, connections_usage)  # type: ignore[no-untyped-call]


def _route_template(scope: Scope) -> str:
    # Un routeur inclus peut ajouter un préfixe absent de scope["route"].path_format.
    partial = "unmatched"
    for candidate in iter_route_contexts(scope["app"].routes):
        if candidate.path_format is None:
            continue
        match, _ = candidate.matches(scope)
        if match == Match.FULL:
            return candidate.path_format
        if match == Match.PARTIAL and partial == "unmatched":
            partial = candidate.path_format
    return partial


class _ResilienceMetrics:
    def __init__(self, registry: CollectorRegistry, service_name: str) -> None:
        self.service_name = service_name
        self.counters = {
            "retry": Counter(
                "market_retry_attempts_total", "Relances des appels sortants.",
                ("service", "target"), registry=registry,
            ),
            "bulkhead_rejection": Counter(
                "market_bulkhead_rejections_total", "Appels refusés par un bulkhead plein.",
                ("service", "target"), registry=registry,
            ),
        }

    def __call__(self, event: _ResilienceEvent, target: str) -> None:
        self.counters[event].labels(self.service_name, target).inc()

    def describe(self) -> tuple[GaugeMetricFamily]:
        return (GaugeMetricFamily(
            "market_circuit_breaker_state", "État du circuit (0 fermé, 1 ouvert, 2 semi-ouvert).",
            labels=("service", "target"),
        ),)

    def collect(self) -> Iterator[GaugeMetricFamily]:
        (metric,) = self.describe()
        for breaker in _live_circuit_breakers():
            metric.add_metric((self.service_name, breaker.name), _breaker_states[breaker.state])
        yield metric


class _HttpMetrics:
    def __init__(self, registry: CollectorRegistry, service_name: str) -> None:
        self.service_name = service_name
        self.requests = Counter(
            "market_http_requests_total", "Requêtes HTTP terminées.",
            ("service", "method", "route", "status"), registry=registry,
        )
        self.duration = Histogram(
            "market_http_request_duration_seconds", "Durée des requêtes HTTP en secondes.",
            ("service", "method", "route"), registry=registry,
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
        )
        self.in_flight = Gauge(
            "market_http_requests_in_flight", "Requêtes HTTP en cours.", ("service",), registry=registry,
        ).labels(service_name)

    def record(self, method: str, route: str, status: int, duration: float) -> None:
        method_label = method if method in _http_methods else "OTHER"
        self.requests.labels(self.service_name, method_label, route, str(status)).inc()
        self.duration.labels(self.service_name, method_label, route).observe(duration)


class _RequestTelemetryMiddleware:
    def __init__(self, app: ASGIApp, metrics: _HttpMetrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in _excluded_paths:
            await self.app(scope, receive, send)
            return

        started = perf_counter()
        status = 500

        async def capture_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        self.metrics.in_flight.inc()
        try:
            await self.app(scope, receive, capture_status)
        finally:
            self.metrics.in_flight.dec()
            duration = perf_counter() - started
            try:
                route = _route_template(scope)
            except Exception:
                route = "unmatched"
            method = scope["method"]
            self.metrics.record(method, route, status, duration)
            _request_logger.info(
                "requête HTTP",
                extra={
                    "method": method,
                    "route": route,
                    "status": status,
                    "duration_ms": round(duration * 1000, 3),
                },
            )


def get_metrics_registry(app: FastAPI) -> CollectorRegistry:
    """Renvoie le registre de l'application après `configure_telemetry`."""
    registry: CollectorRegistry = app.state.market_metrics_registry
    return registry


def configure_telemetry(app: FastAPI, service_name: str) -> TracerProvider:
    """Installe les traces, les journaux HTTP et /metrics avant le démarrage.

    Utiliser un service par processus. Appeler avec le même nom que `configure_logging`.
    Appeler `instrument_engine` sur chaque moteur asynchrone créé, avec le fournisseur renvoyé.
    L'export OTLP/HTTP est activé uniquement par un endpoint explicite.
    """
    with _lock:
        if getattr(app.state, "market_telemetry_provider", None) is not None:
            existing: TracerProvider = app.state.market_telemetry_provider
            return existing
        provider = _tracer_provider(service_name)
        _instrument_clients(provider)
        configure_uvicorn_logging()
        registry = CollectorRegistry()
        resilience_metrics = _ResilienceMetrics(registry, service_name)
        registry.register(resilience_metrics)
        _observe_resilience(resilience_metrics)

        async def scrape(request: Request) -> Response:
            return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

        # Une route Starlette reste accessible même avec des dépendances FastAPI globales.
        app.router.add_route("/metrics", scrape, methods=["GET"], include_in_schema=False)
        app.add_middleware(_RequestTelemetryMiddleware, metrics=_HttpMetrics(registry, service_name))
        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=provider,
            excluded_urls=_excluded_urls,
            exclude_spans=["send", "receive"],
            server_request_hook=_strip_server_query,
        )
        app.state.market_metrics_registry = registry
        app.state.market_telemetry_provider = provider
        return provider
