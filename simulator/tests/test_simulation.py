# ruff: noqa: S311
# Le générateur à graine simule le bruit ; il ne produit aucun secret.
from collections import Counter
from itertools import islice
from random import Random
from uuid import UUID

from market_simulator.events import lifecycle
from market_simulator.simulation import Noise, simulate


def test_duplicate_rate_and_shuffle_are_reproducible_with_seed(instant, clock, publisher):
    def originals(seed=17):
        return tuple(islice(lifecycle([f"shipment-{i}" for i in range(200)], Random(seed), now=lambda: instant), 1000))

    source = originals()
    result = simulate(source, publisher, rng=Random(91), noise=Noise(.3, 0, True), clock=clock, sleep=clock.sleep)
    first = list(publisher.events)
    publisher.events.clear()
    repeat = simulate(originals(), publisher, rng=Random(91), noise=Noise(.3, 0, True), clock=clock, sleep=clock.sleep)
    assert publisher.events == first and result == repeat
    counts = Counter(event.event_id for event in first)
    assert len(counts) == 1000 and set(counts.values()) <= {1, 2}
    assert abs(result.duplicates / 1000 - .3) <= .05
    assert result.published == len(first) == 1000 + result.duplicates
    assert list(dict.fromkeys(event.event_id for event in first)) != [item.event.event_id for item in source]
    assert all(UUID(event.event_id).version == 4 for event in first)
    assert originals(18) != source
    by_id = {item.event.event_id: item.event.envelope() for item in source}
    assert all(event.envelope() == by_id[event.event_id] for event in first)


def test_delays_are_bounded_by_max_delay(instant, clock, publisher):
    source = lifecycle(["shipment-a"], Random(1), now=lambda: instant)
    result = simulate(source, publisher, rng=Random(4), noise=Noise(1, 2.5, False),
                      clock=clock, sleep=clock.sleep)
    assert publisher.finished and result.published == 14 and result.duplicates == 7
    assert clock.waits and all(0 <= delay <= 2.5 for delay in clock.waits)
    assert 0 < clock.now <= 2.5  # Horloge virtuelle : pas d'attente réelle, ni addition des retards en dérive.
    assert [event.status for event in publisher.events[::2]] == [
        "PICKING", "PACKED", "HANDED_TO_CARRIER", "IN_TRANSIT", "AT_HUB", "OUT_FOR_DELIVERY", "DELIVERED"]
