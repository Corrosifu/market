import json
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

import psycopg
import pytest
from market_streaming.pipeline import start_query
from market_streaming.progress import ProgressListener
from market_streaming.store import BatchStore
from pyspark.sql import DataFrame, SparkSession
from testcontainers.community.postgres import PostgresContainer

ROOT = Path(__file__).resolve().parents[4]
SCHEMA = "event_id string, hub_id string, occurred_at timestamp, occupancy_delta int"


@pytest.fixture(scope="module")
def postgres() -> Iterator[str]:
    with PostgresContainer("postgres:16.8-alpine", driver=None) as container:
        yield container.get_connection_url()


@pytest.fixture
def database(postgres: str) -> Iterator[str]:
    with psycopg.connect(postgres, autocommit=True) as conn:
        conn.execute("CREATE ROLE realtime_svc")
        conn.execute("CREATE SCHEMA realtime AUTHORIZATION realtime_svc")
        conn.execute("CREATE SCHEMA delivery")
        conn.execute("CREATE TABLE delivery.hub_occupancy (hub_id text PRIMARY KEY, capacity int, occupied int)")
        conn.execute("INSERT INTO delivery.hub_occupancy VALUES ('A', 4, 0)")
        conn.execute("GRANT USAGE ON SCHEMA delivery TO realtime_svc")
        conn.execute("GRANT SELECT (hub_id, capacity) ON delivery.hub_occupancy TO realtime_svc")
        conn.execute((ROOT / "infra/postgres/init/02-realtime.sql").read_text(encoding="utf-8"))
        yield postgres
        conn.execute("DROP SCHEMA realtime CASCADE")
        conn.execute("DROP SCHEMA delivery CASCADE")
        conn.execute("DROP ROLE realtime_svc")


@pytest.fixture
def store(database: str) -> BatchStore:
    return BatchStore(
        lambda: psycopg.connect(database, options="-c role=realtime_svc"),
        window_minutes=5,
        threshold=Decimal(".75"),
    )


def batch(spark: SparkSession, *events: tuple[int, str | None, int, int | None]) -> DataFrame:
    return spark.createDataFrame(
        [
            (str(UUID(int=event_id)), hub, datetime(2026, 1, 1, 12, minute, tzinfo=UTC), delta)
            for event_id, hub, minute, delta in events
        ],
        SCHEMA,
    )


def test_presence_counts_each_event_id_once(database: str, store: BatchStore, spark: SparkSession):
    events = batch(spark, (1, "A", 0, 1), (2, "UNKNOWN", 0, -1), (3, None, 0, None))
    store.apply(events)
    store.apply(events)

    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT hub_id, present FROM realtime.hub_presence ORDER BY hub_id").fetchall() == [
            ("A", 1), ("UNKNOWN", -1),
        ]
        assert conn.execute("SELECT count(*) FROM realtime.ingested_events").fetchone() == (3,)
        assert conn.execute("SELECT hub_id FROM realtime.hub_occupancy_window").fetchall() == [("A",)]


def test_window_row_counts_entries_exits_and_marks_saturation(database: str, store: BatchStore, spark: SparkSession):
    with psycopg.connect(database) as conn:
        conn.execute("INSERT INTO delivery.hub_occupancy VALUES ('NEGATIVE', 4, 0), ('ZERO', 0, 0)")

    store.apply(batch(spark, (1, "A", 1, 1), (2, "A", 2, 1), (7, "NEGATIVE", 1, -1), (8, "ZERO", 1, 1)))
    store.apply(batch(spark, (3, "A", 3, -1), (4, "A", 6, 1), (5, "A", 7, 1), (6, "A", 7, 0)))

    with psycopg.connect(database) as conn:
        assert conn.execute(
            """
            SELECT window_start, window_end, entered, exited, occupied, capacity, saturated
            FROM realtime.hub_occupancy_window WHERE hub_id = 'A' ORDER BY window_start
            """
        ).fetchall() == [
            (datetime(2026, 1, 1, 12, 0, tzinfo=UTC), datetime(2026, 1, 1, 12, 5, tzinfo=UTC), 2, 1, 3, 4, True),
            (datetime(2026, 1, 1, 12, 5, tzinfo=UTC), datetime(2026, 1, 1, 12, 10, tzinfo=UTC), 2, 0, 3, 4, True),
        ]
        assert conn.execute(
            "SELECT hub_id, present FROM realtime.hub_presence WHERE hub_id <> 'A' ORDER BY hub_id"
        ).fetchall() == [("NEGATIVE", -1), ("ZERO", 1)]
        assert conn.execute(
            "SELECT hub_id, occupied, capacity, saturated FROM realtime.hub_occupancy_window WHERE hub_id <> 'A'"
        ).fetchall() == [("NEGATIVE", -1, 4, False)]
        assert conn.execute("SELECT hub_id FROM realtime.alert_outbox").fetchall() == [("A",)]


def test_alert_is_emitted_once_per_crossing(
    database: str, store: BatchStore, spark: SparkSession,
):
    state = [(True, 1), (True, 1), (False, 1), (True, 2)]
    batches = [
        [(1, "A", 1, 1), (2, "A", 1, 1), (3, "A", 1, 1)],
        [(4, "A", 2, 0)],
        [(5, "A", 3, -1)],
        [(6, "A", 4, 1)],
    ]
    with psycopg.connect(database, autocommit=True) as conn:
        for events, expected in zip(batches, state, strict=True):
            store.apply(batch(spark, *events))
            assert conn.execute(
                "SELECT saturated, crossings FROM realtime.hub_alert_state WHERE hub_id = 'A'"
            ).fetchone() == expected

        alerts = conn.execute("SELECT event_id, payload FROM realtime.alert_outbox").fetchall()
        assert {event_id for event_id, _ in alerts} == {
            uuid5(NAMESPACE_URL, f"market:hub-alert:A:{crossing}") for crossing in (1, 2)
        }
        assert len(alerts) == 2
        for event_id, payload in alerts:
            occurred_at = datetime.fromisoformat(payload.pop("occurred_at"))
            assert occurred_at.tzinfo == UTC
            assert payload == {
                "event_id": str(event_id),
                "event_type": "HubSaturationAlert",
                "schema_version": 1,
                "payload": {"hub_id": "A", "occupancy": 0.75, "threshold": 0.75, "present": 3, "capacity": 4},
            }


def test_outbox_retries_with_same_kafka_key_and_event_id(database: str, store: BatchStore, spark: SparkSession):
    store.apply(batch(spark, (1, "A", 1, 1), (2, "A", 1, 1), (3, "A", 1, 1)))
    deliveries = []

    def interrupted(messages: list[tuple[str, str]]) -> None:
        deliveries.extend(messages)
        raise ConnectionError("acquittement perdu")

    with pytest.raises(ConnectionError, match="acquittement perdu"):
        store.publish_pending(interrupted)
    store.publish_pending(deliveries.extend)
    store.publish_pending(deliveries.extend)

    assert len(deliveries) == 2
    assert deliveries[0] == deliveries[1]
    key, value = deliveries[0]
    assert key == "A"
    assert json.loads(value)["event_id"] == str(uuid5(NAMESPACE_URL, "market:hub-alert:A:1"))
    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT published_at IS NOT NULL FROM realtime.alert_outbox").fetchone() == (True,)


def test_progress_listener_records_a_real_batch(database: str, store: BatchStore, spark: SparkSession, tmp_path: Path):
    source = tmp_path / "input"
    source.mkdir()
    message = json.dumps({
        "event_id": str(UUID(int=1)),
        "event_type": "ShipmentStatusChanged",
        "occurred_at": "2026-01-01T12:00:00Z",
        "payload": {"hub_id": "A", "occupancy_delta": 1},
    })
    (source / "batch.json").write_text(message + "\n{\n", encoding="utf-8")
    listener = ProgressListener(
        lambda: psycopg.connect(database, options="-c role=realtime_svc"), pulse=tmp_path / "pulse",
    )
    spark.streams.addListener(listener)
    try:
        query = start_query(
            spark.readStream.text(source.as_uri()),
            lambda micro_batch, _: store.apply(micro_batch),
            (tmp_path / "checkpoint").as_uri(),
            watermark_minutes=10,
            max_future_minutes=60,
            available_now=True,
        )
        try:
            assert query.awaitTermination(90)
        finally:
            if query.isActive:
                query.stop()
        with psycopg.connect(database, autocommit=True) as conn:
            deadline = time.monotonic() + 10
            while True:
                result = conn.execute(
                    """
                    SELECT input_rows, malformed_rows, processed_rows_per_second > 0, batch_duration_ms >= 0, kafka_lag
                    FROM realtime.stream_progress ORDER BY batch_id
                    """
                ).fetchall()
                if result or time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
            assert result == [(2, 1, True, True, None)]
            assert conn.execute("SELECT present FROM realtime.hub_presence WHERE hub_id = 'A'").fetchone() == (1,)
    finally:
        spark.streams.removeListener(listener)
