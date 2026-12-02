from datetime import UTC, datetime
from pathlib import Path

from delta.tables import DeltaTable
from market_batch.raw.kafka import ingest_topic
from pyspark.sql import DataFrame, SparkSession


def test_raw_ingestion_twice_does_not_duplicate_rows(spark: SparkSession, tmp_path: Path) -> None:
    topic = "orders.events"
    destination = str(tmp_path / "orders_events")
    timestamp = datetime(2026, 11, 27, tzinfo=UTC)
    records = [(0, 10, b"key", b'{"first":true}'), (1, 4, None, b"malformed")]
    requests: list[dict[int, int]] = []

    def read(requested_topic: str, next_offsets: dict[int, int]) -> DataFrame:
        assert requested_topic == topic
        requests.append(next_offsets)
        return spark.createDataFrame(
            [
                (topic, partition, offset, key, value, timestamp)
                for partition, offset, key, value in records
                if offset >= next_offsets.get(partition, 0)
            ],
            "topic STRING, partition INT, offset LONG, key BINARY, value BINARY, timestamp TIMESTAMP",
        )

    ingest_topic(spark, topic, destination, read)
    original = spark.read.format("delta").load(destination).orderBy("partition").collect()
    assert [(row.partition, row.offset, row.key, row.value) for row in original] == [
        (0, 10, "key", '{"first":true}'),
        (1, 4, None, "malformed"),
    ]
    assert all(row.kafka_timestamp == timestamp.replace(tzinfo=None) for row in original)
    assert all(row.ingested_at is not None for row in original)

    ingest_topic(spark, topic, destination, read)
    assert spark.read.format("delta").load(destination).orderBy("partition").collect() == original

    records.extend([(1, 7, b"new", None), (2, 0, b"new partition", b"{}")])
    ingest_topic(spark, topic, destination, read)
    result = spark.read.format("delta").load(destination).orderBy("partition", "offset").collect()
    assert [(row.partition, row.offset, row.value) for row in result] == [
        (0, 10, '{"first":true}'),
        (1, 4, "malformed"),
        (1, 7, None),
        (2, 0, "{}"),
    ]
    assert requests == [{}, {0: 11, 1: 5}, {0: 11, 1: 5}]


def test_absent_topic_is_skipped_without_creating_a_table(spark: SparkSession, tmp_path: Path) -> None:
    destination = str(tmp_path / "shipments_events")

    ingest_topic(spark, "shipments.events", destination, lambda _topic, _offsets: None)

    assert not DeltaTable.isDeltaTable(spark, destination)
