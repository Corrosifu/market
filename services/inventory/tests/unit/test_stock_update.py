import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from market_common import JsonFormatter
from market_inventory.domain.model import Stock
from market_inventory.main import create_app


@pytest.fixture
def stock_update():
    app = create_app()
    update = AsyncMock(return_value=Stock("sku", 7, 2))
    app.state.inventory = SimpleNamespace(set_stock=update)
    return TestClient(app), update


@pytest.mark.parametrize("role", ["ops", "logistics", "admin", "service_account"])
def test_stock_writers_can_create_and_replay_stock_put(stock_update, role):
    client, update = stock_update
    headers = {"X-User-Id": "actor", "X-User-Role": role}
    creation = {"available": 7, "seller_id": "seller"}
    for body in (creation, creation, {"available": 7}):
        response = client.put("/v1/inventory/sku", headers=headers, json=body)
        assert response.status_code == 200
        assert response.json() == {"sku": "sku", "available": 7, "reserved": 2}
    assert [call.args for call in update.await_args_list] == [
        ("sku", 7, "seller"), ("sku", 7, "seller"), ("sku", 7, None),
    ]


@pytest.mark.parametrize("role", ["customer", "client", "seller", "catalog_manager", "analyst"])
def test_stock_put_checks_role_before_body_validation(stock_update, role):
    client, update = stock_update
    response = client.put("/v1/inventory/sku", headers={"X-User-Id": "actor", "X-User-Role": role}, json={})
    assert response.status_code == 403
    update.assert_not_awaited()


@pytest.mark.parametrize("available", [-1, True, 1.5, "3", 2147483648])
def test_stock_put_requires_a_nonnegative_postgres_integer(stock_update, available):
    client, update = stock_update
    headers = {"X-User-Id": "actor", "X-User-Role": "logistics"}
    response = client.put("/v1/inventory/sku", headers=headers, json={"available": available})
    assert response.status_code == 422
    update.assert_not_awaited()


def test_stock_put_logs_actor_and_new_quantity(stock_update, caplog):
    client, _ = stock_update
    headers = {"X-User-Id": "actor", "X-User-Role": "logistics", "Authorization": "Bearer token-for-test"}
    response = client.put("/v1/inventory/sku", headers=headers, json={"available": 7})

    assert response.status_code == 200
    formatter = next(
        handler.formatter for handler in logging.getLogger().handlers if isinstance(handler.formatter, JsonFormatter)
    )
    events = [formatter.format(record) for record in caplog.records if record.getMessage() == "stock_updated"]
    assert [json.loads(event)["stock_update"] for event in events] == [
        {"user_id": "actor", "sku": "sku", "available_after": 7},
    ]
    assert "authorization" not in events[0].lower()
