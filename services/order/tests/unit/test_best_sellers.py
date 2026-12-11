
import httpx
import pytest
from market_order.adapters.dependencies import Dependency
from market_order.adapters.gateways import HttpCatalog
from market_order.config import Settings
from market_order.domain.models import CatalogUnavailable
from market_order.main import create_app


class FakeOrders:
    def __init__(self, items=()):
        self.items, self.calls = list(items), []

    async def best_sellers(self, limit, days):
        self.calls.append((limit, days))
        return self.items


class FakeCatalog:
    def __init__(self, titles=None, error=None):
        self.known, self.error, self.calls = titles or {}, error, []

    async def titles(self, skus):
        self.calls.append(tuple(skus))
        if self.error:
            raise self.error
        return {sku: self.known[sku] for sku in skus if sku in self.known}


def application(orders, catalog):
    app = create_app()
    app.state.orders, app.state.catalog = orders, catalog
    return app


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.mark.anyio
async def test_best_sellers_is_public_ranked_titled_and_free_of_personal_data():
    orders = FakeOrders([("sku-a", 9), ("sku-b", 4)])
    catalog = FakeCatalog({"sku-a": "Mug", "sku-b": "Tasse"})
    async with client(application(orders, catalog)) as http:
        response = await http.get("/v1/orders/best-sellers?limit=2&days=7")  # aucun en-tête d'identité
    assert response.status_code == 200
    body = response.json()
    assert body["items"] == [
        {"rank": 1, "sku": "sku-a", "units_sold": 9, "title": "Mug"},
        {"rank": 2, "sku": "sku-b", "units_sold": 4, "title": "Tasse"},
    ]
    assert body["window_days"] == 7
    assert body["synthetic_data"] is True and body["generated_at"].endswith("Z")
    assert set(body) == {"window_days", "generated_at", "synthetic_data", "items"}
    assert "customer" not in response.text and "seller" not in response.text
    assert orders.calls == [(2, 7)] and catalog.calls == [("sku-a", "sku-b")]


@pytest.mark.anyio
@pytest.mark.parametrize("query", ["limit=0", "limit=21", "limit=x", "days=0", "days=366", "days=1.5"])
async def test_best_sellers_rejects_out_of_range_parameters_before_any_query(query):
    orders = FakeOrders()
    async with client(application(orders, FakeCatalog())) as http:
        response = await http.get(f"/v1/orders/best-sellers?{query}")
    assert response.status_code == 422 and orders.calls == []


@pytest.mark.anyio
async def test_best_sellers_keeps_ranking_with_null_titles_when_catalog_fails_or_ignores_a_sku(caplog):
    orders = FakeOrders([("sku-a", 3), ("gone", 2)])
    async with client(application(orders, FakeCatalog({"sku-a": "Mug"}))) as http:
        partial = (await http.get("/v1/orders/best-sellers")).json()
    assert [item["title"] for item in partial["items"]] == ["Mug", None]
    async with client(application(orders, FakeCatalog(error=CatalogUnavailable("catalogue coupé")))) as http:
        response = await http.get("/v1/orders/best-sellers")
    assert response.status_code == 200
    assert [(item["sku"], item["title"]) for item in response.json()["items"]] == [("sku-a", None), ("gone", None)]
    assert "catalogue" in caplog.text.lower()


@pytest.mark.anyio
async def test_best_sellers_without_confirmed_orders_is_an_empty_200_without_calling_the_catalog():
    catalog = FakeCatalog()
    async with client(application(FakeOrders([]), catalog)) as http:
        response = await http.get("/v1/orders/best-sellers")
    assert response.status_code == 200
    assert response.json()["items"] == [] and catalog.calls == []


def catalog_over(handler):
    settings = Settings.model_validate({"ORDERS_DB_PASSWORD": "unit-only"})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return HttpCatalog(Dependency("catalog", "http://catalog", 1, http, settings)), http


@pytest.mark.anyio
async def test_catalog_titles_make_one_call_and_skip_skus_unusable_in_a_url():
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"items": [
            {"sku": "a", "title": "Mug", "amount": "7.25", "currency": "GBP"},
        ]})

    catalog, http = catalog_over(respond)
    async with http:
        titles = await catalog.titles(("a", "b", "bad,sku", " pad", "x" * 65, ""))
    assert titles == {"a": "Mug"}
    (call,) = calls
    assert call.url.params["skus"] == "a,b"


@pytest.mark.anyio
async def test_catalog_titles_raise_catalog_unavailable_when_catalog_is_down():
    def respond(request):
        raise httpx.ConnectError("catalogue inaccessible")

    catalog, http = catalog_over(respond)
    async with http:
        with pytest.raises(CatalogUnavailable):
            await catalog.titles(("a",))
