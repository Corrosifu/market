from fastapi.testclient import TestClient
from market_order.main import create_app


def test_metrics_are_available_outside_openapi():
    app = create_app()
    client = TestClient(app)

    assert client.get("/absent").status_code == 404
    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert 'service="order"' in response.text
    assert "/metrics" not in app.openapi()["paths"]


def test_inventory_and_payment_circuits_are_exposed_at_startup(monkeypatch):
    from unittest.mock import AsyncMock

    from market_order import main

    monkeypatch.setenv("ORDERS_DB_PASSWORD", "test")
    monkeypatch.setenv("DELIVERY_URL", "http://delivery:8000")
    monkeypatch.setattr(main, "periodic", AsyncMock())
    with TestClient(create_app()) as client:
        samples = client.get("/metrics").text.splitlines()

    for target in ("payment", "inventory"):
        assert f'market_circuit_breaker_state{{service="order",target="{target}"}} 0.0' in samples
