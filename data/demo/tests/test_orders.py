import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from data.demo import orders
from data.demo.__main__ import main
from data.demo.orders import OrderBody, run_orders


@pytest.fixture
def local_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    config = tmp_path / "demo-settings"
    monkeypatch.setattr(orders, "DOTENV", config)
    monkeypatch.setenv("ENVIRONMENT", "local")
    for name in ("MARKET_GATEWAY_URL", "DEMO_CUSTOMER_PASSWORD", "DEMO_CLIENT_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    return config


def test_guard_refuses_without_network(
    monkeypatch: pytest.MonkeyPatch, local_config: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    request = Mock(return_value=(404, b""))
    monkeypatch.setattr(orders, "_request", request)
    monkeypatch.delenv("ENVIRONMENT")
    local_config.write_text("ENVIRONMENT=local\n", encoding="utf-8")
    assert run_orders(1, 0, 42) == 1
    assert "exporter ENVIRONMENT=local" in capsys.readouterr().err

    monkeypatch.setenv("ENVIRONMENT", "local")
    for url in ("http://example.test", "https://localhost", "http://localhost@example.test", "http://[::1]example.test"):
        monkeypatch.setenv("MARKET_GATEWAY_URL", url)
        assert run_orders(1, 0, 42) == 1
        assert "MARKET_GATEWAY_URL" in capsys.readouterr().err
    request.assert_not_called()


def test_password_defaults_apply_only_when_absent(
    monkeypatch: pytest.MonkeyPatch, local_config: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    def reply(
        gateway: str, path: str, *, payload: dict[str, str] | None = None, **kwargs: object,
    ) -> tuple[int, bytes]:
        assert gateway == "http://[::1]:8080"
        if path == "/v1/auth/login":
            assert payload is not None
            passwords.append(payload["password"])
            return 200, b'{"access_token":"token"}'
        if path == "/v1/catalog/categories":
            return 200, b'{"items":[]}'
        if path.startswith("/v1/catalog/products?"):
            return 200, b'{"items":[{"sku":"A","availability":"available"}]}'
        assert path == "/v1/orders"
        return 201, b""

    passwords: list[str] = []
    monkeypatch.setenv("MARKET_GATEWAY_URL", "http://[::1]:8080")
    monkeypatch.setattr(orders, "_request", reply)
    assert run_orders(1, 0, 42) == 0
    expected_passwords = ["change-me-local"] * 2
    assert passwords == expected_passwords

    local_config.write_text(
        '# Commentaire\nexport DEMO_CUSTOMER_PASSWORD="client # démo" # commentaire\n'
        "DEMO_CLIENT_PASSWORD='autre # démo'\n",
        encoding="utf-8",
    )
    assert run_orders(1, 0, 42) == 0
    expected_passwords.extend(["client # démo", "autre # démo"])
    assert passwords == expected_passwords

    monkeypatch.setenv("DEMO_CUSTOMER_PASSWORD", "")
    assert run_orders(1, 0, 42) == 1
    monkeypatch.delenv("DEMO_CUSTOMER_PASSWORD")
    local_config.write_text("DEMO_CLIENT_PASSWORD='' # volontairement vide\n", encoding="utf-8")
    assert run_orders(1, 0, 42) == 1
    assert passwords == expected_passwords
    output = capsys.readouterr()
    assert all(password not in output.out + output.err for password in passwords)


def test_order_http_refusals_are_counted_without_failing_the_command(
    monkeypatch: pytest.MonkeyPatch, local_config: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    skus = ["A", "B", "C", "D", "E"]
    products = [{"sku": sku, "availability": "available"} for sku in [*skus, "A"]]
    products.extend([
        {"sku": "F", "availability": "low_stock"},
        {"sku": "G", "availability": "out_of_stock"},
    ])
    payloads: list[OrderBody] = []
    failures: set[int] = set()
    login_status = 200

    def reply(
        gateway: str, path: str, *, payload: OrderBody | None = None, **kwargs: object,
    ) -> tuple[int, bytes]:
        if path == "/v1/catalog/categories":
            return 200, b'{"items":[]}'
        if path.startswith("/v1/catalog/products?"):
            return 200, json.dumps({"items": [*products, {"sku": None, "availability": "available"}]}).encode()
        if path == "/v1/auth/login":
            return login_status, b'{"access_token":"token"}'
        assert path == "/v1/orders" and payload is not None
        index = len(payloads) % 20
        payloads.append(payload)
        if index in failures:
            raise ConnectionResetError
        return {0: 409, 1: 422}.get(index, 201), b""

    monkeypatch.setattr(orders, "_request", reply)
    assert run_orders(20, 0, 42) == 0
    output = capsys.readouterr().out
    assert "Commandes acceptées : 18." in output
    assert "HTTP 409 : 1, HTTP 422 : 1" in output

    failures.add(2)
    assert run_orders(20, 0, 42) == 1
    assert "Requêtes sans réponse HTTP : 1." in capsys.readouterr().out
    assert payloads[:20] == payloads[20:]
    assert {len(order["lines"]) for order in payloads} == {1, 2, 3, 4}
    for order in payloads:
        selected = {line["sku"] for line in order["lines"]}
        assert len(selected) == len(order["lines"])
        assert selected <= set(skus)
    assert {line["quantity"] for order in payloads for line in order["lines"]} == {1, 2, 3}

    for login_status in (401, 403):
        assert run_orders(1, 0, 42) == 1
        assert f"HTTP {login_status}" in capsys.readouterr().err
    assert len(payloads) == 40


@pytest.mark.parametrize(("option", "minimum", "maximum"), [(None, 0.23, 0.37), ("0.8", 0.73, 0.87)])
def test_demo_orders_cli_controls_share_of_low_stock_lines(
    monkeypatch: pytest.MonkeyPatch, local_config: Path, option: str | None, minimum: float, maximum: float,
) -> None:
    products = [
        {"sku": f"{availability}-{i}", "availability": availability}
        for availability in ("available", "low", "out_of_stock") for i in range(5)
    ]
    selected: list[str] = []

    def reply(gateway: str, path: str, *, payload: OrderBody | None = None, **kwargs: object) -> tuple[int, bytes]:
        assert gateway == "http://127.0.0.1:8080"
        if path == "/v1/catalog/categories":
            return 200, b'{"items":[]}'
        if path.startswith("/v1/catalog/products?"):
            return 200, json.dumps({"items": products}).encode()
        if path == "/v1/auth/login":
            return 200, b'{"access_token":"token"}'
        assert path == "/v1/orders" and payload is not None
        skus = {line["sku"] for line in payload["lines"]}
        assert len(skus) == len(payload["lines"])
        selected.extend(skus)
        return 201, b""

    monkeypatch.setattr(orders, "_request", reply)
    argv = ["data.demo", "orders", "--count", "200", "--interval", "0", "--seed", "42"]
    if option is not None:
        argv.extend(("--low-share", option))
    monkeypatch.setattr("sys.argv", argv)
    assert main() == 0
    assert all(sku.startswith(("available-", "low-")) for sku in selected)
    assert minimum <= sum(sku.startswith("low-") for sku in selected) / len(selected) <= maximum
