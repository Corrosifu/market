import json
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest
from market_streaming.progress import ProgressListener, ProgressMetrics
from prometheus_client import CollectorRegistry
from pyspark.sql.streaming.listener import QueryProgressEvent


def test_progress_metrics_publish_batch_units_and_accumulate_malformed_rows() -> None:
    registry = CollectorRegistry()
    metrics = ProgressMetrics(registry)
    report = {
        "batchId": 8,
        "timestamp": "2026-01-01T00:00:00.250Z",
        "numInputRows": 20,
        "inputRowsPerSecond": 3.5,
        "processedRowsPerSecond": 4.25,
        "durationMs": {"triggerExecution": 90},
        "sources": [{
            "description": "KafkaV2[Subscribe[shipments.events]]",
            "latestOffset": {"shipments.events": {"0": 19}},
            "endOffset": {"shipments.events": {"0": 12}},
        }],
        "observedMetrics": {"message_validation": {"malformed_rows": 2}},
    }

    metrics.publish(report)
    metrics.publish({
        **report,
        "batchId": 9,
        "timestamp": "2026-01-01T00:00:01.250Z",
        "observedMetrics": {"message_validation": {"malformed_rows": 1}},
    })

    assert registry.get_sample_value("market_spark_input_rows_per_second") == 3.5
    assert registry.get_sample_value("market_spark_processed_rows_per_second") == 4.25
    assert registry.get_sample_value("market_spark_batch_duration_seconds") == 0.09
    assert registry.get_sample_value("market_spark_kafka_lag_records") == 7
    assert registry.get_sample_value("market_spark_last_batch_timestamp_seconds") == 1767225601.25
    assert registry.get_sample_value("market_spark_malformed_rows_total") == 3


def test_listener_publishes_kafka_end_offsets_only_after_nonempty_batch(tmp_path: Path) -> None:
    registry = CollectorRegistry()
    connect = MagicMock()
    listener = ProgressListener(connect, pulse=tmp_path / "pulse", metrics=ProgressMetrics(registry))
    metric = "market_spark_processed_offset"
    first_partition = {"topic": "shipments.events", "partition": "0"}
    second_partition = {"topic": "shipments.events", "partition": "1"}

    def report_batch(batch_id: int, rows: int, first_offset: int, second_offset: int) -> None:
        report = {
            "batchId": batch_id,
            "timestamp": f"2026-01-01T00:00:0{batch_id}.000Z",
            "numInputRows": rows,
            "sources": [{
                "description": "KafkaV2[Subscribe[shipments.events]]",
                "latestOffset": {"shipments.events": {"0": 20, "1": 40}} if rows else None,
                "endOffset": {"shipments.events": {"0": first_offset, "1": second_offset}},
            }],
        }
        event = Mock(spec=QueryProgressEvent)
        event.progress.json = json.dumps(report)
        listener.onQueryProgress(event)

    report_batch(0, 0, 7, 11)
    assert registry.get_sample_value(metric, first_partition) is None
    assert registry.get_sample_value(metric, second_partition) is None

    report_batch(0, 3, 10, 11)
    assert registry.get_sample_value(metric, first_partition) == 10
    assert registry.get_sample_value(metric, second_partition) == 11

    report_batch(1, 0, 12, 14)
    assert registry.get_sample_value(metric, first_partition) == 12
    assert registry.get_sample_value(metric, second_partition) == 14
    assert registry.get_sample_value("market_spark_last_batch_timestamp_seconds") == 1767225600
    connect.assert_called_once_with()


def test_listener_inserts_batch_when_metrics_publication_fails(
    tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    connect = MagicMock()
    metrics = Mock(spec=ProgressMetrics)
    metrics.publish.side_effect = RuntimeError("publication impossible")
    listener = ProgressListener(connect, pulse=tmp_path / "pulse", metrics=metrics)
    event = Mock(spec=QueryProgressEvent)
    event.progress.json = json.dumps({"batchId": 8, "numInputRows": 20, "sources": []})

    listener.onQueryProgress(event)

    execute = connect.return_value.__enter__.return_value.execute
    execute.assert_called_once()
    statement, batch = execute.call_args.args
    assert "INSERT INTO realtime.stream_progress" in statement
    assert batch["batch_id"] == 8
    assert batch["input_rows"] == 20
    assert "publication impossible" in caplog.text
