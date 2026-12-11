from fastapi.testclient import TestClient
from market_payment.main import create_app


def test_metrics_are_available_outside_openapi():
    app = create_app()
    client = TestClient(app)

    assert client.get("/absent").status_code == 404
    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert 'service="payment"' in response.text
    assert "/metrics" not in app.openapi()["paths"]


def test_startup_instruments_the_database_engine(monkeypatch):
    from unittest.mock import Mock

    from market_payment import main

    monkeypatch.setenv("PAYMENT_DB_PASSWORD", "test")
    spy = Mock(wraps=main.instrument_engine)
    monkeypatch.setattr(main, "instrument_engine", spy)
    app = create_app()

    with TestClient(app):
        spy.assert_called_once_with(
            app.state.payments.engine, tracer_provider=app.state.market_telemetry_provider
        )
