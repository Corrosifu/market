import logging

from prometheus_client import CollectorRegistry, start_http_server
from pyspark.sql import DataFrame, SparkSession

from market_streaming.kafka import Kafka
from market_streaming.pipeline import start_query
from market_streaming.progress import PULSE, ProgressListener, ProgressMetrics
from market_streaming.settings import Settings
from market_streaming.store import BatchStore


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    PULSE.unlink(missing_ok=True)
    settings = Settings.from_environment()
    spark = (
        SparkSession.builder.master("local[2]")
        .appName("market-hub-presence")
        .config("spark.ui.enabled", "false")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.sql.session.timeZone", "UTC")
        .getOrCreate()
    )
    store = BatchStore(
        settings.connect, window_minutes=settings.window_minutes, threshold=settings.saturation_threshold,
    )
    kafka = Kafka(spark, settings.kafka_bootstrap_servers)
    registry = CollectorRegistry()
    listener = ProgressListener(settings.connect, metrics=ProgressMetrics(registry))

    def consume(batch: DataFrame, batch_id: int) -> None:
        store.apply(batch)
        store.publish_pending(kafka.publish)

    try:
        kafka.ensure_topics()
        store.publish_pending(kafka.publish)
        start_http_server(9108, addr="0.0.0.0", registry=registry)  # noqa: S104 -- réseau Docker interne
        spark.streams.addListener(listener)
        query = start_query(
            kafka.read_shipments(settings.max_offsets_per_trigger),
            consume,
            settings.checkpoint_dir,
            watermark_minutes=settings.watermark_minutes,
            max_future_minutes=settings.max_future_minutes,
        )
        query.awaitTermination()
    finally:
        spark.stop()
        PULSE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
