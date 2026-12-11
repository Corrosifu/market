import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge
from pyspark.sql.streaming.listener import (
    QueryIdleEvent,
    QueryProgressEvent,
    QueryStartedEvent,
    QueryTerminatedEvent,
    StreamingQueryListener,
)

from market_streaming.pipeline import VALIDATION_METRIC
from market_streaming.store import OpenConnection

LOGGER = logging.getLogger(__name__)
PULSE = Path("/tmp/market-spark-pulse")  # noqa: S108


def _kafka_sources(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [source for source in report["sources"] if source["description"].startswith("Kafka")]


@dataclass(frozen=True)
class Progress:
    batch_id: int
    input_rows: int
    input_rows_per_second: float | None
    processed_rows_per_second: float | None
    batch_duration_ms: int | None
    kafka_lag: int | None
    malformed_rows: int

    @classmethod
    def from_spark(cls, report: dict[str, Any]) -> "Progress":
        sources = _kafka_sources(report)
        lag = None
        if sources and all(
            source.get("latestOffset") is not None and source.get("endOffset") is not None for source in sources
        ):
            lag = sum(
                max(0, latest - source["endOffset"].get(topic, {}).get(partition, 0))
                for source in sources
                for topic, partitions in source["latestOffset"].items()
                for partition, latest in partitions.items()
            )
        return cls(
            batch_id=report["batchId"],
            input_rows=report["numInputRows"],
            input_rows_per_second=report.get("inputRowsPerSecond"),
            processed_rows_per_second=report.get("processedRowsPerSecond"),
            batch_duration_ms=report.get("durationMs", {}).get("triggerExecution"),
            kafka_lag=lag,
            malformed_rows=report.get("observedMetrics", {}).get(VALIDATION_METRIC, {}).get("malformed_rows", 0),
        )


class ProgressMetrics:
    def __init__(self, registry: CollectorRegistry) -> None:
        self._input_rate = Gauge(
            "market_spark_input_rows_per_second", "Lignes reçues par seconde", registry=registry,
        )
        self._processed_rate = Gauge(
            "market_spark_processed_rows_per_second", "Lignes traitées par seconde", registry=registry,
        )
        self._duration = Gauge(
            "market_spark_batch_duration_seconds", "Durée du déclenchement en secondes", registry=registry,
        )
        self._lag = Gauge(
            "market_spark_kafka_lag_records", "Messages Kafka restant à lire", registry=registry,
        )
        self._timestamp = Gauge(
            "market_spark_last_batch_timestamp_seconds", "Horodatage Unix du dernier lot", registry=registry,
        )
        self._malformed = Counter(
            "market_spark_malformed_rows_total", "Lignes mal formées écartées", registry=registry,
        )
        self._offset = Gauge(
            "market_spark_processed_offset", "Offset de fin de lot Kafka", ["topic", "partition"], registry=registry,
        )
        self._seen_nonempty_batch = False

    def publish(self, report: dict[str, Any]) -> Progress:
        progress = Progress.from_spark(report)
        if progress.input_rows > 0:
            if progress.input_rows_per_second is not None:
                self._input_rate.set(progress.input_rows_per_second)
            if progress.processed_rows_per_second is not None:
                self._processed_rate.set(progress.processed_rows_per_second)
            if progress.batch_duration_ms is not None:
                self._duration.set(progress.batch_duration_ms / 1000)
            if progress.kafka_lag is not None:
                self._lag.set(progress.kafka_lag)
            self._timestamp.set(datetime.fromisoformat(report["timestamp"]).timestamp())
            self._malformed.inc(progress.malformed_rows)
            self._seen_nonempty_batch = True

        if self._seen_nonempty_batch:
            for source in _kafka_sources(report):
                for topic, partitions in (source.get("endOffset") or {}).items():
                    for partition, offset in partitions.items():
                        self._offset.labels(topic=topic, partition=partition).set(offset)

        return progress


class ProgressListener(StreamingQueryListener):
    def __init__(
        self, connect: OpenConnection, pulse: Path = PULSE, *, metrics: ProgressMetrics | None = None,
    ) -> None:
        self._connect = connect
        self._pulse = pulse
        self._metrics = metrics

    def onQueryStarted(self, event: QueryStartedEvent) -> None:
        LOGGER.info("Requête de streaming démarrée (%s)", event.runId)

    def onQueryProgress(self, event: QueryProgressEvent) -> None:
        self._pulse.touch()
        report = json.loads(event.progress.json)
        batch = None
        if self._metrics is not None:
            try:
                batch = self._metrics.publish(report)
            except Exception:
                LOGGER.exception("Échec de la publication des métriques du lot %s", report.get("batchId"))
        if batch is None:
            batch = Progress.from_spark(report)
        if batch.input_rows == 0:
            return

        progress = asdict(batch)
        print(json.dumps({"event": "stream_progress", **progress}), flush=True)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO realtime.stream_progress (
                    batch_id, recorded_at, input_rows, input_rows_per_second, processed_rows_per_second,
                    batch_duration_ms, kafka_lag, malformed_rows
                )
                VALUES (
                    %(batch_id)s, now(), %(input_rows)s, %(input_rows_per_second)s, %(processed_rows_per_second)s,
                    %(batch_duration_ms)s, %(kafka_lag)s, %(malformed_rows)s
                )
                ON CONFLICT (batch_id) DO UPDATE SET
                    recorded_at = EXCLUDED.recorded_at, input_rows = EXCLUDED.input_rows,
                    input_rows_per_second = EXCLUDED.input_rows_per_second,
                    processed_rows_per_second = EXCLUDED.processed_rows_per_second,
                    batch_duration_ms = EXCLUDED.batch_duration_ms, kafka_lag = EXCLUDED.kafka_lag,
                    malformed_rows = EXCLUDED.malformed_rows
                """,
                progress,
            )

    def onQueryIdle(self, event: QueryIdleEvent) -> None:
        self._pulse.touch()

    def onQueryTerminated(self, event: QueryTerminatedEvent) -> None:
        self._pulse.unlink(missing_ok=True)
