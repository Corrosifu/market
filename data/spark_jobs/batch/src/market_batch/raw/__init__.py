"""Point d'entrée de la zone raw du lakehouse."""

import logging
from functools import partial

from market_batch.common.settings import Settings
from market_batch.common.spark import spark_builder
from market_batch.raw.demo import ARCHIVE_NAME, ARCHIVE_SHA256, ingest_archive
from market_batch.raw.kafka import ingest_topic, read_kafka

_LOGGER = logging.getLogger(__name__)
_RAW_ROOT = "s3a://raw"


def run(settings: Settings) -> None:
    spark = spark_builder(settings).getOrCreate()
    try:
        read = partial(read_kafka, spark, settings.kafka_bootstrap_servers)
        for topic in ("shipments.events", "orders.events"):
            table = topic.replace(".", "_")
            ingest_topic(spark, topic, f"{_RAW_ROOT}/{table}", read)

        archive = settings.demo_data_dir / ARCHIVE_NAME
        if archive.exists():
            ingest_archive(spark, archive, ARCHIVE_SHA256, _RAW_ROOT)
        else:
            _LOGGER.warning("Cache de démonstration absent (%s). Lancez make fetch-data.", archive)
    finally:
        spark.stop()
