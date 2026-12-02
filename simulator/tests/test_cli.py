import json
from collections import Counter
from uuid import UUID

import pytest
from market_simulator import events
from market_simulator.__main__ import main


def test_cli_reports_confirmed_counts(publisher, capsys):
    seen = []

    def factory(bootstrap):
        seen.append(bootstrap)
        return publisher

    assert main(["--scenario", "lifecycle", "--shipment", "a", "--shipment", "b", "--duplicate-rate", "1",
                 "--seed", "3"], publisher_factory=factory) == 0
    output = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert output[-1] == {"published": 28, "duplicates": 14, "ignored": 0}
    assert publisher.finished and len(publisher.events) == 28 and len(seen) == 1
    assert {event.shipment_id for event in publisher.events} == {"a", "b"}


def test_cli_rejects_invalid_options_before_creating_publisher():
    def forbidden(bootstrap):
        pytest.fail("Une option invalide ne doit ouvrir aucun producteur")

    for option in [["--speed", "nan"], ["--duplicate-rate", "1.1"], ["--max-delay-seconds", "-1"]]:
        with pytest.raises(SystemExit) as error:
            main(["--scenario", "lifecycle", "--shipment", "s", *option], publisher_factory=forbidden)
        assert error.value.code == 2


def test_cli_returns_failure_without_success_summary_when_delivery_fails(publisher, capsys):
    def fail():
        raise RuntimeError("broker sans acquittement")

    publisher.finish = fail
    assert main(["--scenario", "lifecycle", "--shipment", "s"], publisher_factory=lambda _: publisher) == 1
    output = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert output and not any("published" in row for row in output)
    assert any(row.get("level") == "ERROR" for row in output)


def test_hub_burst_brings_presence_to_requested_occupancy(publisher, instant, monkeypatch):
    monkeypatch.setattr(events, "utc_now", lambda: instant)
    assert main(["--scenario", "hub-burst", "--hub", "HUB-A", "--occupancy", "0.85"],
                publisher_factory=lambda _: publisher) == 0
    assert publisher.finished and len(publisher.events) == 9
    publisher.events.clear()
    publisher.finished = False

    # En flottant binaire, 0.14 * 50 est légèrement supérieur à 7.
    assert main(["--scenario", "hub-burst", "--hub", "HUB-A", "--occupancy", "0.14",
                 "--capacity", "50", "--seed", "42"], publisher_factory=lambda _: publisher) == 0
    assert publisher.finished and len(publisher.events) == 7
    assert len({event.event_id for event in publisher.events}) == 7
    assert len({event.shipment_id for event in publisher.events}) == 7
    for event in publisher.events:
        assert UUID(event.event_id).version == UUID(event.shipment_id).version == 4
        assert (event.hub_id, event.status, event.occupancy_delta) == ("HUB-A", "AT_HUB", 1)
        assert event.occurred_at.isoformat() == instant.isoformat()


def test_count_publishes_exactly_n_distinct_events_with_duplicates(publisher, instant, monkeypatch, capsys):
    monkeypatch.setattr(events, "utc_now", lambda: instant)
    assert main(["--scenario", "count", "--events", "5", "--duplicate-rate", "1", "--seed", "42"],
                publisher_factory=lambda _: publisher) == 0
    assert publisher.finished and len(publisher.events) == 10
    counts = Counter(event.event_id for event in publisher.events)
    assert len(counts) == 5 and set(counts.values()) == {2}
    originals = {}
    for event in publisher.events:
        envelope = event.envelope()
        assert envelope == originals.setdefault(event.event_id, envelope)
        assert (event.status, event.hub_id, event.occupancy_delta) == ("IN_TRANSIT", None, None)
        assert event.occurred_at.isoformat() == instant.isoformat()
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {"published": 10, "duplicates": 5, "ignored": 0}
