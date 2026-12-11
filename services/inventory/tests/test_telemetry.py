from fastapi.testclient import TestClient
from market_inventory.main import create_app


def test_metrics_are_available_outside_openapi():
    app = create_app()
    client = TestClient(app)

    assert client.get("/absent").status_code == 404
    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert 'service="inventory"' in response.text
    assert "/metrics" not in app.openapi()["paths"]
