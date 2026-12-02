import logging
from datetime import date
from pathlib import Path

import pytest
from market_batch.consumption.hubs import write_hub_daily_stats
from pyspark.sql import SparkSession


def test_hub_daily_stats_counts_entries_and_exits_per_day(spark: SparkSession, tmp_path: Path) -> None:
    source = str(tmp_path / "staging" / "shipment_events")
    target = str(tmp_path / "consumption" / "hub_daily_stats")
    shipments = spark.sql("""
        SELECT * FROM VALUES
          ('hub-a', timestamp '2026-11-26 19:00:00-05:00', 1, 'sh-1', 'platform'),
          ('hub-a', timestamp '2026-11-27 01:00:00+00:00', -1, 'sh-1', 'platform'),
          ('hub-a', timestamp '2026-11-27 02:00:00+00:00', 0, 'sh-2', 'platform'),
          ('hub-a', timestamp '2026-11-27 03:00:00+00:00', NULL, 'sh-3', 'platform'),
          ('hub-a', timestamp '2026-11-27 05:00:00+00:00', -1, 'sh-4', 'synthetic'),
          ('hub-b', timestamp '2026-11-27 05:00:00+00:00', 1, 'sh-1', 'platform'),
          ('hub-a', timestamp '2026-11-27 23:05:00-01:00', 1, 'sh-1', 'platform')
        AS events(hub_id, occurred_at, occupancy_delta, shipment_id, provenance_kind)
    """)
    shipments.write.format("delta").save(source)
    write_hub_daily_stats(spark, source, target)

    def results() -> set[tuple]:
        return {tuple(row) for row in spark.read.format("delta").load(target).collect()}

    assert results() == {
        ("hub-a", date(2026, 11, 27), 1, 1, 3, "platform"),
        ("hub-a", date(2026, 11, 27), 0, 1, 1, "synthetic"),
        ("hub-a", date(2026, 11, 28), 1, 0, 1, "platform"),
        ("hub-b", date(2026, 11, 27), 1, 0, 1, "platform"),
    }
    shipments.where("hub_id = 'hub-b'").write.format("delta").mode("overwrite").save(source)
    write_hub_daily_stats(spark, source, target)
    assert results() == {("hub-b", date(2026, 11, 27), 1, 0, 1, "platform")}


def test_missing_shipments_are_ignored(spark: SparkSession, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    source = tmp_path / "shipment_events"
    target = tmp_path / "hub_daily_stats"
    with caplog.at_level(logging.WARNING):
        write_hub_daily_stats(spark, str(source), str(target))
    assert str(source) in caplog.text
    assert not target.exists()
