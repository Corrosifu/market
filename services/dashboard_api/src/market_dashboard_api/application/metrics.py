"""Indicateurs de performance de l'onglet Observabilité, lus dans Prometheus.

Les requêtes PromQL sont fixées ici : l'interface ne peut pas envoyer de requête libre à Prometheus.
Les noms de métriques sont ceux des tableaux Grafana (`infra/observability/grafana/dashboards`).
"""
import asyncio
import json
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlencode, urlsplit

from market_common.resilience import (
    Bulkhead,
    BulkheadFullError,
    CallTimeoutError,
    CircuitBreaker,
    CircuitOpenError,
    RetryPolicy,
    call_resilient,
)
from market_dashboard_api.adapters.http import TRANSIENT_FAILURES, RequestHttp, SourceResponseError
from market_dashboard_api.config import Settings
from market_dashboard_api.models import (
    MetricChart,
    MetricKpi,
    Metrics,
    MetricSeries,
    MetricUnit,
    MetricWindow,
    ServiceMetrics,
)

WINDOW_MINUTES: dict[MetricWindow, int] = {"15m": 15, "30m": 30, "1h": 60, "3h": 180}
POINTS_PER_CHART = 60
SERVICE_JOBS = ("auth", "catalog", "order", "inventory", "payment", "delivery", "dashboard-api")
_JOBS = "|".join(SERVICE_JOBS)
_NOT_STREAM = 'route!="/v1/dashboard/stream"'  # le flux SSE reste ouvert : sa durée n'est pas une latence

GATEWAY_RPS = "sum(rate(nginx_http_requests_total[1m]))"
ORDERS_PER_SECOND = 'sum(rate(market_http_requests_total{job="order",method="POST",route="/v1/orders"}[1m]))'
KAFKA_MESSAGES = "sum(rate(kafka_topic_partition_current_offset[1m]))"
ORDER_P95_MS = ("1000 * histogram_quantile(0.95, sum by (le) (rate(market_http_request_duration_seconds_bucket"
                '{job="order",method="POST",route="/v1/orders"}[1m])))')
READS_P95_MS = ("1000 * histogram_quantile(0.95, sum by (le) (rate(market_http_request_duration_seconds_bucket"
                f'{{method="GET",{_NOT_STREAM}}}[1m])))')
SPARK_BATCH = "max(market_spark_batch_duration_seconds)"
ERROR_PERCENT = ('100 * (sum(rate(market_http_requests_total{status=~"5.."}[1m])) or vector(0))'
                 " / sum(rate(market_http_requests_total[1m]))")
KAFKA_LAG = "max(kafka_consumergroup_lag)"
COMPENSATIONS = "sum(rate(market_saga_compensations_total[1m]))"
SPARK_AGE = "time() - max(market_spark_last_batch_timestamp_seconds > 0)"
SPARK_INPUT = "max(market_spark_input_rows_per_second)"
SPARK_PROCESSED = "max(market_spark_processed_rows_per_second)"


@dataclass(frozen=True)
class KpiSpec:
    key: str
    label: str
    group: Literal["throughput", "latency", "transfer"]
    unit: MetricUnit
    query: str
    objective: Callable[[Settings], float] | None = None


KPIS = (
    KpiSpec("gateway_rps", "Requêtes par seconde à travers la passerelle", "throughput", "per_second", GATEWAY_RPS),
    KpiSpec("orders_per_second", "Commandes passées par seconde", "throughput", "per_second", ORDERS_PER_SECOND),
    KpiSpec("kafka_messages", "Messages Kafka par seconde", "throughput", "per_second", KAFKA_MESSAGES),
    KpiSpec("order_p95", "Commande (saga complète), p95", "latency", "ms", ORDER_P95_MS,
            lambda settings: settings.observability_latency_objective_ms),
    KpiSpec("reads_p95", "Lectures des services, p95", "latency", "ms", READS_P95_MS,
            lambda settings: settings.observability_latency_objective_ms),
    KpiSpec("spark_batch", "Durée du dernier lot Spark", "latency", "seconds", SPARK_BATCH),
    KpiSpec("error_percent", "Réponses en erreur (5xx)", "transfer", "percent", ERROR_PERCENT,
            lambda settings: settings.observability_error_objective_percent),
    KpiSpec("kafka_lag", "Retard maximal d'un consommateur Kafka", "transfer", "messages", KAFKA_LAG,
            lambda settings: settings.observability_kafka_lag_objective),
    KpiSpec("compensations", "Compensations de la saga par seconde", "transfer", "per_second", COMPENSATIONS),
    KpiSpec("spark_age", "Âge du dernier lot Spark", "transfer", "seconds", SPARK_AGE),
)


@dataclass(frozen=True)
class ChartSpec:
    key: str
    title: str
    unit: MetricUnit
    series: tuple[tuple[str, str, str], ...]
    objective: Callable[[Settings], float] | None = None


CHARTS = (
    ChartSpec("throughput", "Débit", "per_second", (
        ("gateway", "Passerelle", GATEWAY_RPS), ("orders", "Commandes", ORDERS_PER_SECOND),
        ("kafka", "Kafka", KAFKA_MESSAGES))),
    ChartSpec("latency", "Latence (p95)", "ms", (
        ("orders", "Commande", ORDER_P95_MS), ("reads", "Lectures", READS_P95_MS)),
        lambda settings: settings.observability_latency_objective_ms),
    ChartSpec("kafka_lag", "Retard des consommateurs Kafka", "messages", (("lag", "Retard maximal", KAFKA_LAG),),
              lambda settings: settings.observability_kafka_lag_objective),
    ChartSpec("spark", "Temps réel : débit Spark", "per_second", (
        ("input", "Entrée", SPARK_INPUT), ("processed", "Traitement", SPARK_PROCESSED))),
)

SERVICE_QUERIES = {
    "up": f'sum by (job) (up{{job=~"{_JOBS}"}})',
    "rps": f'sum by (job) (rate(market_http_requests_total{{job=~"{_JOBS}"}}[1m]))',
    "p95": ("1000 * histogram_quantile(0.95, sum by (job, le) (rate(market_http_request_duration_seconds_bucket"
            f'{{job=~"{_JOBS}",{_NOT_STREAM}}}[1m])))'),
    "errors": f'sum by (job) (rate(market_http_requests_total{{job=~"{_JOBS}",status=~"5.."}}[1m]))',
}

READ_FAILURES = (*TRANSIENT_FAILURES, ValueError, CircuitOpenError, BulkheadFullError, CallTimeoutError)


class PrometheusUnavailable(Exception):
    """Prometheus n'a pas répondu ou a refusé la requête."""


def _number(raw: str) -> float | None:
    value = float(raw)
    return value if math.isfinite(value) else None


def _peak(value: float | None, sampled: float | None) -> float | None:
    """Le pic échantillonné (un point par pas) peut manquer la dernière minute : il ne descend pas sous la valeur."""
    known = [number for number in (value, sampled) if number is not None]
    return max(known) if known else None


class Prometheus:
    def __init__(self, url: str, transport: RequestHttp) -> None:
        address = urlsplit(url)
        if address.scheme not in {"http", "https"} or not address.hostname:
            raise ValueError("PROMETHEUS_URL doit être une URL HTTP(S)")
        self._url = url.rstrip("/")
        self._transport = transport
        self._retry = RetryPolicy(retry_on=TRANSIENT_FAILURES)
        self._breaker = CircuitBreaker("prometheus", failure_threshold=3, reset_timeout_seconds=10,
                                       failure_types=TRANSIENT_FAILURES)
        self._bulkhead = Bulkhead("prometheus", max_concurrent=8)
        # Une lecture lance une trentaine de requêtes : elles attendent leur tour au lieu d'être refusées
        # par le bulkhead, qui reste la protection contre les lectures concurrentes de plusieurs onglets.
        self._queue = asyncio.Semaphore(4)

    async def _get(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        async def decode() -> list[dict[str, Any]]:
            status, body = await self._transport(f"{self._url}{path}?{urlencode(params)}", {})
            if status >= 500 or status == 429:
                raise SourceResponseError(status)
            if not 200 <= status < 300:
                raise ValueError(status)
            payload = json.loads(body)
            if payload.get("status") != "success":
                raise ValueError("réponse Prometheus en échec")
            return list(payload["data"]["result"])

        try:
            async with self._queue:
                return await call_resilient(decode, idempotent=True, timeout_seconds=1.5, retry=self._retry,
                                            breaker=self._breaker, bulkhead=self._bulkhead)
        except READ_FAILURES:
            raise PrometheusUnavailable from None

    async def instant(self, query: str, at: float) -> list[tuple[dict[str, str], float | None]]:
        result = await self._get("/api/v1/query", {"query": query, "time": f"{at:.3f}"})
        return [(item["metric"], _number(item["value"][1])) for item in result]

    async def scalar(self, query: str, at: float) -> float | None:
        values = [value for _, value in await self.instant(query, at)]
        return values[0] if values else None

    async def series(self, query: str, start: float, end: float, step: int) -> list[tuple[float, float]]:
        result = await self._get("/api/v1/query_range",
                                 {"query": query, "start": f"{start:.3f}", "end": f"{end:.3f}", "step": str(step)})
        if not result:
            return []
        points = [(float(at), _number(raw)) for at, raw in result[0]["values"]]
        return [(at, value) for at, value in points if value is not None]


class PerformanceMetrics:
    def __init__(self, settings: Settings, transport: RequestHttp, wall_clock: Callable[[], float] = time.time) -> None:
        self._settings = settings
        self._prometheus = Prometheus(settings.prometheus_url, transport)
        self._wall_clock = wall_clock
        self._cache: dict[MetricWindow, tuple[float, Metrics]] = {}
        self._lock = asyncio.Lock()

    async def read(self, window: MetricWindow, clock: Callable[[], float]) -> Metrics:
        async with self._lock:
            cached = self._cache.get(window)
            if cached is not None and clock() - cached[0] < self._settings.dashboard_metrics_cache_seconds:
                return cached[1]
            metrics = await self._collect(window)
            self._cache[window] = (clock(), metrics)
            return metrics

    async def _collect(self, window: MetricWindow) -> Metrics:
        minutes = WINDOW_MINUTES[window]
        step = max(15, minutes * 60 // POINTS_PER_CHART)
        now = self._wall_clock()
        empty = Metrics(available=False, window=window, step_seconds=step, kpis=[], charts=[], services=[])
        try:
            await self._prometheus.scalar("vector(1)", now)  # une seule sonde : pas de rafale si Prometheus manque
        except PrometheusUnavailable:
            return empty
        try:
            kpis, charts, services = await asyncio.gather(
                self._kpis(window, step, now), self._charts(minutes, step, now), self._services(now))
        except PrometheusUnavailable:
            return empty
        return Metrics(available=True, window=window, step_seconds=step, kpis=kpis, charts=charts, services=services)

    async def _kpis(self, window: MetricWindow, step: int, now: float) -> list[MetricKpi]:
        async def one(spec: KpiSpec) -> MetricKpi:
            value, peak = await asyncio.gather(
                self._prometheus.scalar(spec.query, now),
                self._prometheus.scalar(f"max_over_time(({spec.query})[{window}:{step}s])", now))
            objective = spec.objective(self._settings) if spec.objective else None
            status: Literal["ok", "exceeded", "tracked", "no_data"]
            if value is None:
                status = "no_data"
            elif objective is None:
                status = "tracked"
            else:
                status = "ok" if value <= objective else "exceeded"
            return MetricKpi(key=spec.key, label=spec.label, group=spec.group, unit=spec.unit, value=value,
                             peak=_peak(value, peak), objective=objective, status=status)

        return list(await asyncio.gather(*(one(spec) for spec in KPIS)))

    async def _charts(self, minutes: int, step: int, now: float) -> list[MetricChart]:
        start = now - minutes * 60

        async def one(spec: ChartSpec) -> MetricChart:
            points = await asyncio.gather(*(self._prometheus.series(query, start, now, step)
                                            for _, _, query in spec.series))
            return MetricChart(
                key=spec.key, title=spec.title, unit=spec.unit,
                objective=spec.objective(self._settings) if spec.objective else None,
                series=[MetricSeries(key=key, label=label, points=values)
                        for (key, label, _), values in zip(spec.series, points, strict=True)])

        return list(await asyncio.gather(*(one(spec) for spec in CHARTS)))

    async def _services(self, now: float) -> list[ServiceMetrics]:
        names = list(SERVICE_QUERIES)
        results = await asyncio.gather(*(self._prometheus.instant(SERVICE_QUERIES[name], now) for name in names))
        by_job = {name: {metric.get("job", ""): value for metric, value in result}
                  for name, result in zip(names, results, strict=True)}
        items = []
        for job in SERVICE_JOBS:
            rps = by_job["rps"].get(job)
            errors = by_job["errors"].get(job, 0.0)
            up = by_job["up"].get(job)
            items.append(ServiceMetrics(
                service=job,
                instances_up=None if up is None else round(up),
                requests_per_second=rps,
                p95_ms=by_job["p95"].get(job),
                error_percent=100 * (errors or 0.0) / rps if rps else None,
            ))
        return items
