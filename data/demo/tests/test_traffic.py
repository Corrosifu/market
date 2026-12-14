from collections.abc import Sequence
from pathlib import Path

import pytest

from data.demo import orders, traffic
from data.demo.traffic import Every, TrafficSettings, run_traffic


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def local_gateway(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(orders, "DOTENV", tmp_path / "absent")
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.delenv("MARKET_GATEWAY_URL", raising=False)
    monkeypatch.setattr(orders, "_catalog_skus", lambda gateway: (["A", "B", "C"], ["LOW"]))
    monkeypatch.setattr(orders, "_login", lambda gateway, settings: ["t1", "t2"])


def run(settings: TrafficSettings) -> tuple[list[tuple[str, dict]], list[list[str]], list[str]]:
    clock = FakeClock()
    sent: list[tuple[str, dict]] = []
    launched: list[list[str]] = []
    printed: list[str] = []

    def send(gateway: str, path: str, **kwargs: object) -> int:
        assert gateway == "http://127.0.0.1:8080"
        sent.append((path, kwargs))
        return 201 if path == "/v1/orders" else 200

    def simulator(arguments: Sequence[str]) -> None:
        launched.append(list(arguments))

    assert run_traffic(settings, send=send, simulator=simulator, clock=clock, sleep=clock.sleep,
                       out=printed.append) == 0
    return sent, launched, printed


def test_one_minute_follows_each_rhythm(local_gateway: None) -> None:
    sent, launched, printed = run(TrafficSettings(reads_per_second=2, orders_per_minute=6, failure_share=0.5,
                                                  events_every_seconds=30, events_per_batch=40, minutes=1, seed=7))
    reads = [path for path, _ in sent if path.startswith("/v1/catalog/products?")]
    placed = [kwargs for path, kwargs in sent if path == "/v1/orders"]
    assert 118 <= len(reads) <= 121
    assert len(placed) == 6
    assert all(kwargs["token"] in {"t1", "t2"} and kwargs["headers"]["Idempotency-Key"] for kwargs in placed)
    failing = [kwargs for kwargs in placed if kwargs["headers"].get("X-Simulate-Failure") == "payment"]
    assert 0 < len(failing) < 6
    assert {line["sku"] for kwargs in placed for line in kwargs["body"]["lines"]} <= {"A", "B", "C", "LOW"}
    assert launched == [["--scenario", "count", "--events", "40", "--duplicate-rate", "0.1"]] * 2
    assert sum(line.startswith("[") for line in printed) == 5  # un état toutes les 10 s, puis le bilan
    assert printed[-1].startswith("Arrêt.") and "commandes " in printed[-1]


def test_zero_orders_skips_login_and_orders_and_a_single_burst(
        local_gateway: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(orders, "_login", lambda gateway, settings: pytest.fail("connexion inutile"))
    sent, launched, _ = run(TrafficSettings(orders_per_minute=0, events_per_batch=0, burst_after_seconds=20,
                                            burst_hub="HUB-LOC-2", minutes=2))
    assert all(path != "/v1/orders" for path, _ in sent)
    assert launched == [["--scenario", "hub-burst", "--hub", "HUB-LOC-2", "--capacity", "300", "--occupancy", "0.9"]]


def test_refuses_outside_local_environment(
        local_gateway: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("ENVIRONMENT")
    assert run_traffic(TrafficSettings(minutes=1), send=lambda *a, **k: pytest.fail("aucun envoi")) == 1
    assert "ENVIRONMENT=local" in capsys.readouterr().err


def test_every_does_not_catch_up_a_late_schedule() -> None:
    every = Every(1, 0)
    assert every.due(0) and not every.due(0.5)
    assert every.due(10) and not every.due(10.5) and every.due(11)
    assert not Every(0, 0).due(1_000)


def test_cli_rejects_negative_rhythms(monkeypatch: pytest.MonkeyPatch) -> None:
    from data.demo.__main__ import main

    monkeypatch.setattr(traffic, "run_traffic", lambda settings: pytest.fail("non lancé"))
    monkeypatch.setattr("sys.argv", ["data.demo", "traffic", "--orders-per-minute", "-1"])
    with pytest.raises(SystemExit):
        main()
