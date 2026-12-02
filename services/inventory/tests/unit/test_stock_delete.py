from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from market_inventory.domain.model import ReservationConflict
from market_inventory.main import create_app


@pytest.fixture
def stock_delete():
    app = create_app()
    delete = AsyncMock(return_value=True)
    app.state.inventory = SimpleNamespace(delete_stock=delete)
    return TestClient(app), delete


@pytest.mark.parametrize("role", ["ops", "logistics", "admin", "service_account"])
def test_delete_returns_204_then_404_on_replay(stock_delete, role):
    client, delete = stock_delete
    delete.side_effect = [True, False]
    headers = {"X-User-Id": "actor", "X-User-Role": role}
    first = client.delete("/v1/inventory/sku", headers=headers)
    assert first.status_code == 204 and first.content == b""
    assert client.delete("/v1/inventory/sku", headers=headers).status_code == 404
    assert [call.args for call in delete.await_args_list] == [("sku",), ("sku",)]


def test_delete_returns_conflict_when_stock_has_reservation_history(stock_delete):
    client, delete = stock_delete
    delete.side_effect = ReservationConflict("Stock déjà réservé")
    headers = {"X-User-Id": "actor", "X-User-Role": "logistics"}
    assert client.delete("/v1/inventory/sku", headers=headers).status_code == 409


@pytest.mark.parametrize("role", ["customer", "client", "seller", "catalog_manager", "analyst"])
def test_delete_denies_non_writers_before_touching_stock(stock_delete, role):
    client, delete = stock_delete
    assert client.delete("/v1/inventory/sku", headers={"X-User-Id": "actor", "X-User-Role": role}).status_code == 403
    delete.assert_not_awaited()
