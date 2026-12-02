from random import Random
from uuid import NAMESPACE_URL, uuid5

import pytest
from market_simulator.replay import replay
from market_simulator.simulation import Counters, simulate


def test_replay_maps_package_rows_to_contract(replay_csv, clock, publisher):
    counters = Counters()
    source = list(replay(replay_csv, counters, chunk_size=2))
    assert [row.arrival_sequence for row in source] == [1, 2, 3]
    assert [row.message_id for row in source] == ["m1", "m2", "m3"]
    assert source[1].duplicate and source[1].transport_delay_injected
    assert counters.ignored == 1
    first = source[0].event.envelope()
    assert first == {
        "event_id": str(uuid5(NAMESPACE_URL, "market:shipment-event:SHIP_SYN_a-E01")),
        "event_type": "ShipmentStatusChanged", "schema_version": 1,
        "occurred_at": "2026-05-01T12:01:00+00:00",
        "payload": {"shipment_id": "SHIP_SYN_a", "status": "AT_HUB", "hub_id": "HUB_SYN_01",
                    "occupancy_delta": 1, "source_event_id": "SHIP_SYN_a-E01"},
    }
    assert source[1].event.envelope() == first
    assert source[2].event.status == "OUT_FOR_DELIVERY" and source[2].event.occupancy_delta == -1
    assert source[2].event.hub_id is None
    result = simulate(source, publisher, rng=Random(0), speed=2, counters=counters,  # noqa: S311 -- Simulation.
                      clock=clock, sleep=clock.sleep)
    assert clock.waits == [1, 1] and clock.now == 2
    assert (result.published, result.duplicates, result.ignored) == (3, 1, 1)


def test_malformed_replay_fails_before_publishing_any_message(replay_csv, publisher, clock):
    replay_csv.write_text(replay_csv.read_text().replace("OUT_FOR_DELIVERY", "UNKNOWN_STATUS"), encoding="utf-8")
    with pytest.raises(ValueError, match="Statut"):
        simulate(replay(replay_csv, Counters(), chunk_size=1), publisher,
                 rng=Random(0), clock=clock, sleep=clock.sleep)  # noqa: S311 -- Simulation.
    assert not publisher.events
