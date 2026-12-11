import asyncio

from fastapi.testclient import TestClient
from market_dashboard_api.main import create_app


def test_metrics_are_available_outside_openapi():
    app = create_app()
    client = TestClient(app)

    assert client.get("/absent").status_code == 404
    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert 'service="dashboard_api"' in response.text
    assert "/metrics" not in app.openapi()["paths"]


def test_health_probe_exposes_its_circuit_and_retries_under_order():
    from market_dashboard_api.adapters.http import HttpSource

    calls = 0
    unavailable = False

    async def transport(url, headers):
        nonlocal calls
        calls += 1
        if calls == 1 or unavailable:
            raise OSError("test")
        return 200, b""

    app = create_app()

    source = HttpSource("order", "http://order:8000", transport)
    assert asyncio.run(source.health()).status == "ok"
    client = TestClient(app)
    metrics = client.get("/metrics").text
    assert 'market_retry_attempts_total{service="dashboard_api",target="order"} 1.0' in metrics
    assert 'market_retry_attempts_total{service="dashboard_api",target="order-probe"}' not in metrics

    unavailable = True
    assert asyncio.run(source.health()).status == "down"

    metrics = client.get("/metrics").text
    assert 'market_circuit_breaker_state{service="dashboard_api",target="order"} 0.0' in metrics
    assert 'market_circuit_breaker_state{service="dashboard_api",target="order-probe"} 1.0' in metrics
