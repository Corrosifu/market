import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from market_streaming.pipeline import start_query
from pyspark.sql import DataFrame, SparkSession


def event(event_id: int, minute: int, delta: int = 1) -> dict:
    return {
        "event_id": str(UUID(int=event_id)),
        "event_type": "ShipmentStatusChanged",
        "occurred_at": f"2026-01-01T12:{minute:02d}:00Z",
        "payload": {"hub_id": "A", "occupancy_delta": delta},
    }


def write_batch(directory: Path, name: str, messages: list[dict | str]) -> None:
    directory.mkdir(exist_ok=True)
    (directory / name).write_text(
        "\n".join(message if isinstance(message, str) else json.dumps(message) for message in messages),
        encoding="utf-8",
    )


def run_batch(spark: SparkSession, path: Path) -> tuple[list[str], int]:
    accepted = []

    def consume(batch: DataFrame, batch_id: int) -> None:
        accepted.extend(row.event_id for row in batch.collect())

    query = start_query(
        spark.readStream.text((path / "input").as_uri()),
        consume,
        (path / "checkpoint").as_uri(),
        watermark_minutes=10,
        max_future_minutes=60,
        available_now=True,
    )
    try:
        assert query.awaitTermination(90)
        malformed = sum(
            item.get("observedMetrics", {}).get("message_validation", {}).get("malformed_rows", 0)
            for item in query.recentProgress
        )
    finally:
        if query.isActive:
            query.stop()
    return accepted, malformed


def test_event_older_than_watermark_is_dropped(spark: SparkSession, tmp_path: Path):
    src = tmp_path / "input"
    write_batch(src, "first.json", [event(1, 20)])
    assert run_batch(spark, tmp_path) == ([str(UUID(int=1))], 0)

    write_batch(src, "second.json", [event(2, 9), event(3, 15)])
    assert run_batch(spark, tmp_path) == ([str(UUID(int=3))], 0)


def test_malformed_message_is_skipped_and_counted(spark: SparkSession, tmp_path: Path):
    missing_time = event(3, 50)
    del missing_time["occurred_at"]
    write_batch(
        tmp_path / "input",
        "batch.json",
        [
            event(1, 20),
            event(2, 50) | {"event_id": "invalid"},
            missing_time,
            event(4, 50, 2),
            event(5, 50) | {"payload": {"hub_id": "A", "occupancy_delta": 0.5}},
            event(6, 50) | {"occurred_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat()},
            event(7, 50) | {"payload": {"hub_id": "A" * 65, "occupancy_delta": 1}},
            event(8, 50) | {"payload": {"hub_id": "", "occupancy_delta": 1}},
            event(9, 50) | {"payload": {"hub_id": "é" * 33, "occupancy_delta": 1}},
            event(10, 20) | {"payload": {"hub_id": "A" * 64, "occupancy_delta": 1}},
            "{",
        ],
    )
    accepted, malformed = run_batch(spark, tmp_path)
    assert set(accepted) == {str(UUID(int=1)), str(UUID(int=10))}
    assert malformed == 9
