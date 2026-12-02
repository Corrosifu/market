from datetime import UTC, datetime

import pytest


@pytest.fixture
def instant():
    return datetime(2026, 5, 1, 12, tzinfo=UTC)


class Clock:
    def __init__(self):
        self.now = 0.0
        self.waits = []

    def __call__(self):
        return self.now

    def sleep(self, duration):
        assert duration >= 0
        self.waits.append(duration)
        self.now += duration


class RecordingPublisher:
    def __init__(self):
        self.events = []
        self.finished = False

    def send(self, event):
        self.events.append(event)

    def finish(self):
        self.finished = True


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def publisher():
    return RecordingPublisher()


@pytest.fixture
def replay_csv(tmp_path):
    import csv

    columns = ["event_id", "shipment_id", "event_sequence", "event_type", "event_at", "hub_id", "occupancy_delta",
               "provenance_kind", "message_id", "received_at", "duplicate_copy", "transport_delay_injected",
               "arrival_sequence"]
    rows = [
        ["SHIP_SYN_a-E02", "SHIP_SYN_a", "2", "OUT_FOR_DELIVERY", "2026-05-01T12:02:00", "", "-1",
         "synthetic", "m3", "2026-05-01T12:00:04", "False", "False", "3"],
        ["SHIP_SYN_a-E01", "SHIP_SYN_a", "1", "AT_HUB", "2026-05-01T12:01:00", "HUB_SYN_01", "1",
         "synthetic", "m1", "2026-05-01T12:00:00", "False", "False", "1"],
        ["SHIP_SYN_a-E01", "SHIP_SYN_a", "1", "AT_HUB", "2026-05-01T12:01:00", "HUB_SYN_01", "1",
         "synthetic", "m2", "2026-05-01T12:00:02", "True", "True", "2"],
        ["SHIP_SYN_a-E03", "SHIP_SYN_a", "3", "RETURN_PROCESSED", "2026-05-01T12:04:00", "", "0",
         "synthetic", "m4", "2026-05-01T12:00:06", "False", "False", "4"],
    ]
    path = tmp_path / "event_deliveries.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)
    return path
