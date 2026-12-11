import pytest
from fastapi.testclient import TestClient
from market_inventory.domain.model import Stock
from market_inventory.main import create_app


class StockReader:
    rows = [Stock("a", 3, 1), Stock("b", 0, 2), Stock("c", 8, 0)]

    async def stock(self, sku):
        return next((row for row in self.rows if row.sku == sku), None)

    async def list_stock(self, limit, offset, skus):
        matches = [row for row in self.rows if skus is None or row.sku in skus]
        return matches[offset:offset + limit], len(matches)


@pytest.fixture
def client():
    app = create_app()
    app.state.inventory = StockReader()
    return TestClient(app)


@pytest.mark.parametrize("role,single,listing", [
    ("client", 403, 403), ("customer", 403, 403),
    ("seller", 403, 403), ("catalog_manager", 403, 403),
    ("ops", 200, 200), ("logistics", 200, 200),
    ("analyst", 200, 200), ("admin", 200, 200), ("service_account", 200, 200),
])
def test_stock_role_matrix(client, role, single, listing):
    headers = {"X-User-Id": "user", "X-User-Role": role}
    assert client.get("/v1/inventory/a", headers=headers).status_code == single
    assert client.get("/v1/inventory", headers=headers).status_code == listing
    assert client.get("/v1/inventory?skus=a", headers=headers).status_code == listing


def test_stock_page_counts_matches_and_keeps_total_beyond_last_page(client):
    headers = {"X-User-Id": "caller", "X-User-Role": "service_account"}
    result = client.get("/v1/inventory?skus=c,a,unknown&limit=1&offset=1", headers=headers)
    assert result.status_code == 200
    assert result.json() == {"items": [{"sku": "c", "available": 8, "reserved": 0}], "total": 2}
    assert client.get("/v1/inventory?offset=10", headers=headers).json() == {"items": [], "total": 3}
    assert client.get("/v1/inventory?limit=101", headers=headers).status_code == 422
    assert client.get("/v1/inventory?skus=a,,b", headers=headers).status_code == 422
    assert client.get("/v1/inventory/missing", headers=headers).status_code == 404


def test_anonymous_single_stock_and_grouped_stock_require_identity(client):
    assert client.get("/v1/inventory/a").status_code == 401
    assert client.get("/v1/inventory?skus=a").status_code == 401


def test_stock_filter_accepts_at_most_fifty_skus(client):
    headers = {"X-User-Id": "caller", "X-User-Role": "service_account"}
    skus = ["a", *(f"sku-{index}" for index in range(49))]
    assert client.get("/v1/inventory", params={"skus": ",".join(skus)}, headers=headers).status_code == 200
    assert client.get("/v1/inventory", params={"skus": ",".join([*skus, "a"])}, headers=headers).status_code == 422


@pytest.mark.parametrize("method,kwargs", [("GET", {}), ("PUT", {"json": {"available": 7}}), ("DELETE", {})])
def test_stock_path_rejects_an_oversized_sku(client, method, kwargs):
    headers = {"X-User-Id": "actor", "X-User-Role": "logistics"}
    response = client.request(method, f"/v1/inventory/{'a' * 65}", headers=headers, **kwargs)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["path", "sku"]


def test_stock_filter_limits_each_sku_to_64_characters(client):
    headers = {"X-User-Id": "caller", "X-User-Role": "service_account"}
    for length, status in ((64, 200), (65, 422)):
        params = {"skus": f"a,{'b' * length}"}
        assert client.get("/v1/inventory", params=params, headers=headers).status_code == status


def test_stock_filter_limits_the_raw_list_length(client):
    headers = {"X-User-Id": "caller", "X-User-Role": "service_account"}
    skus = ",".join(["a" * 64] * 50)
    assert client.get("/v1/inventory", params={"skus": skus}, headers=headers).status_code == 200
    assert client.get("/v1/inventory", params={"skus": skus + " "}, headers=headers).status_code == 422
