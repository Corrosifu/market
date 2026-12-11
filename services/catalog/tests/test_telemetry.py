import pytest
from fastapi.testclient import TestClient
from market_catalog.main import create_app
from market_catalog.settings import CatalogSettings
from pydantic import SecretStr


def test_metrics_are_available_outside_openapi():
    app = create_app(CatalogSettings(mongo_url=SecretStr("mongodb://unused.invalid/catalog")))
    client = TestClient(app)

    assert client.get("/absent").status_code == 404
    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert 'service="catalog"' in response.text
    assert "/metrics" not in app.openapi()["paths"]


@pytest.mark.anyio
async def test_inventory_delete_exposes_its_circuit_and_retries_under_inventory(monkeypatch):
    from unittest.mock import MagicMock, Mock

    from market_catalog.adapters import inventory

    connection = MagicMock()
    connection.getresponse.return_value.__enter__.return_value = Mock(status=204)
    connect = Mock(side_effect=[OSError("test"), connection])
    monkeypatch.setattr(inventory, "HTTPConnection", connect)
    app = create_app(CatalogSettings(mongo_url=SecretStr("mongodb://unused.invalid/catalog")))

    await app.state.inventory.delete_stock("sku")

    metrics = TestClient(app).get("/metrics").text
    assert 'market_retry_attempts_total{service="catalog",target="inventory"} 1.0' in metrics
    assert 'market_retry_attempts_total{service="catalog",target="inventory-delete"}' not in metrics

    connect.side_effect = OSError("test")
    with pytest.raises(OSError):
        await app.state.inventory.delete_stock("sku")

    metrics = TestClient(app).get("/metrics").text
    assert 'market_circuit_breaker_state{service="catalog",target="inventory"} 0.0' in metrics
    assert 'market_circuit_breaker_state{service="catalog",target="inventory-delete"} 1.0' in metrics
