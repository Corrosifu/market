import asyncio
import json
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from market_dashboard_api.application import metrics as performance
from market_dashboard_api.config import Settings
from market_dashboard_api.main import create_app

ANALYST = {"X-User-Id": "lecteur", "X-User-Role": "analyst"}
TEST_KEY = "test-key" * 4


class FakePrometheus:
    """Répond aux requêtes PromQL du dashboard ; les autres sources restent injoignables."""

    def __init__(self) -> None:
        self.down = False
        self.calls: Counter[str] = Counter()
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    @staticmethod
    def _vector(value: str, metric: dict[str, str] | None = None) -> dict[str, object]:
        return {"metric": metric or {}, "value": [1_797_000_000, value]}

    def _instant(self, query: str) -> list[dict[str, object]]:
        if query == performance.SERVICE_QUERIES["up"]:
            return [self._vector("2", {"job": "order"}), self._vector("0", {"job": "payment"})]
        if query == performance.SERVICE_QUERIES["rps"]:
            return [self._vector("4", {"job": "order"}), self._vector("0", {"job": "payment"})]
        if query == performance.SERVICE_QUERIES["p95"]:
            return [self._vector("120", {"job": "order"}), self._vector("NaN", {"job": "payment"})]
        if query == performance.SERVICE_QUERIES["errors"]:
            return [self._vector("1", {"job": "order"})]
        base = query.removeprefix("max_over_time((").split(")[", 1)[0]
        peak = query.startswith("max_over_time(")
        values = {
            performance.ORDER_P95_MS: "1500", performance.READS_P95_MS: "80",
            performance.SPARK_AGE: None, performance.GATEWAY_RPS: "2.5", "vector(1)": "1",
        }
        if peak and base == performance.READS_P95_MS:
            return [self._vector("25")]  # pic échantillonné plus bas que la dernière minute
        value = values.get(base, "0.5")
        if value is None:
            return []
        return [self._vector(str(float(value) * 2) if peak else value)]

    async def get(self, url: str, headers: dict[str, str]) -> tuple[int, bytes]:
        await asyncio.sleep(0.001)  # des réponses non instantanées : les requêtes se chevauchent comme en vrai
        request = urlsplit(url)
        if request.hostname != "prometheus":
            raise OSError("source absente du test")
        if self.down:
            raise OSError("prometheus arrêté")
        self.calls[request.path] += 1
        query = parse_qs(request.query)["query"][0]
        if request.path == "/api/v1/query_range":
            result = [{"metric": {}, "values": [[100, "1"], [130, "NaN"], [160, "3"]]}]
        else:
            result = self._instant(query)
        return 200, json.dumps({"status": "success", "data": {"result": result}}).encode()


@contextmanager
def client_for(prometheus: FakePrometheus) -> Iterator[TestClient]:
    settings = Settings.model_validate({
        "pseudonymization_key": TEST_KEY,
        "dashboard_db_password": "",
        "observability_latency_objective_ms": 1000,
        "observability_error_objective_percent": 5,
    })
    with TestClient(create_app(settings=settings, request_http=prometheus.get, clock=prometheus.clock)) as client:
        yield client


def test_metrics_compare_each_indicator_to_its_configured_objective() -> None:
    prometheus = FakePrometheus()
    with client_for(prometheus) as client:
        response = client.get("/v1/dashboard/metrics?window=30m", headers=ANALYST)
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is True
    assert (body["window"], body["step_seconds"]) == ("30m", 30)
    kpis = {kpi["key"]: kpi for kpi in body["kpis"]}
    assert kpis["order_p95"] == {
        "key": "order_p95", "label": "Commande (saga complète), p95", "group": "latency", "unit": "ms",
        "value": 1500, "peak": 3000, "objective": 1000, "status": "exceeded",
    }
    assert (kpis["reads_p95"]["status"], kpis["reads_p95"]["objective"]) == ("ok", 1000)
    assert (kpis["reads_p95"]["value"], kpis["reads_p95"]["peak"]) == (80, 80)  # le pic ne descend pas sous la valeur
    assert (kpis["error_percent"]["objective"], kpis["error_percent"]["status"]) == (5, "ok")
    assert (kpis["gateway_rps"]["value"], kpis["gateway_rps"]["status"]) == (2.5, "tracked")
    assert (kpis["spark_age"]["value"], kpis["spark_age"]["status"]) == (None, "no_data")
    assert [chart["key"] for chart in body["charts"]] == ["throughput", "latency", "kafka_lag", "spark"]
    latency = body["charts"][1]
    assert latency["objective"] == 1000
    assert latency["series"][0]["points"] == [[100, 1], [160, 3]]  # les NaN de Prometheus sont écartés


def test_services_report_instances_traffic_latency_and_errors() -> None:
    with client_for(FakePrometheus()) as client:
        services = {item["service"]: item for item in
                    client.get("/v1/dashboard/metrics", headers=ANALYST).json()["services"]}
    assert list(services) == list(performance.SERVICE_JOBS)
    assert services["order"] == {"service": "order", "instances_up": 2, "requests_per_second": 4,
                                 "p95_ms": 120, "error_percent": 25}
    assert services["payment"] == {"service": "payment", "instances_up": 0, "requests_per_second": 0,
                                   "p95_ms": None, "error_percent": None}
    assert services["auth"]["instances_up"] is None


def test_metrics_say_unavailable_with_a_single_probe_when_prometheus_is_down() -> None:
    prometheus = FakePrometheus()
    prometheus.down = True
    with client_for(prometheus) as client:
        response = client.get("/v1/dashboard/metrics?window=1h", headers=ANALYST)
    assert response.status_code == 200
    assert response.json() == {"available": False, "window": "1h", "step_seconds": 60,
                               "kpis": [], "charts": [], "services": []}


def test_metrics_are_cached_briefly_per_window() -> None:
    prometheus = FakePrometheus()
    with client_for(prometheus) as client:
        client.get("/v1/dashboard/metrics", headers=ANALYST)
        first = sum(prometheus.calls.values())
        client.get("/v1/dashboard/metrics", headers=ANALYST)
        assert sum(prometheus.calls.values()) == first
        prometheus.now = 10
        client.get("/v1/dashboard/metrics", headers=ANALYST)
        assert sum(prometheus.calls.values()) == 2 * first


def test_metrics_check_role_and_window() -> None:
    with client_for(FakePrometheus()) as client:
        customer = {"X-User-Id": "c", "X-User-Role": "customer"}
        assert client.get("/v1/dashboard/metrics", headers=customer).status_code == 403
        assert client.get("/v1/dashboard/metrics").status_code == 401
        assert client.get("/v1/dashboard/metrics?window=2d", headers=ANALYST).status_code == 422
