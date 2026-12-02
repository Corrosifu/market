"""Publie les agrégats, le rapport de qualité et le dictionnaire du lakehouse."""

import logging

from market_batch.common.settings import Settings
from market_batch.common.spark import spark_builder
from market_batch.consumption.hubs import write_hub_daily_stats
from market_batch.consumption.quality import write_quality_report
from market_batch.dictionary import dictionary_path, write_dictionary

_LOGGER = logging.getLogger(__name__)


def run(settings: Settings) -> None:
    spark = spark_builder(settings).getOrCreate()
    try:
        write_hub_daily_stats(spark, "s3a://staging/shipment_events", "s3a://consumption/hub_daily_stats")
        write_quality_report(spark, "s3a://staging", "s3a://consumption/quality_report")
        try:
            write_dictionary(spark, dictionary_path(settings))
        except OSError as error:
            # Le dictionnaire est un document : son écriture ne doit pas faire échouer les données.
            _LOGGER.warning("Dictionnaire de données non écrit : %s", error)
    finally:
        spark.stop()
