import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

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
        sources = [source for source in report["sources"] if source["description"].startswith("Kafka")]
        lag = None
        if sources and all(
            source["latestOffset"] is not None and source["endOffset"] is not None for source in sources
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


class ProgressListener(StreamingQueryListener):
    def __init__(self, connect: OpenConnection, pulse: Path = PULSE) -> None:
        self._connect = connect
        self._pulse = pulse

    def onQueryStarted(self, event: QueryStartedEvent) -> None:
        LOGGER.info("Requête de streaming démarrée (%s)", event.runId)

    def onQueryProgress(self, event: QueryProgressEvent) -> None:
        self._pulse.touch()
        if event.progress.numInputRows == 0:
            return

        progress = asdict(Progress.from_spark(json.loads(event.progress.json)))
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
