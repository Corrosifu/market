import logging
from collections.abc import Mapping

from delta.tables import DeltaTable
from pyspark.sql import SparkSession

from market_batch.common.settings import Settings
from market_batch.common.spark import spark_builder

LOGGER = logging.getLogger(__name__)
TABLES = {
    "staging": ("shipment_events", "orders", "order_items"),
    "curated": ("order_lines",),
    "consumption": ("hub_daily_stats", "quality_report"),
}


def register_tables(spark: SparkSession, zone_locations: Mapping[str, str]) -> None:
    """Publie dans le catalogue les tables Delta déjà écrites dans chaque zone."""
    for zone, tables in TABLES.items():
        zone_location = zone_locations[zone].rstrip("/") + "/"
        spark.sql(f"CREATE DATABASE IF NOT EXISTS {zone} LOCATION '{zone_location}_warehouse'")
        for table in tables:
            name = f"{zone}.{table}"
            location = f"{zone_location}{table}"
            if not DeltaTable.isDeltaTable(spark, location):
                LOGGER.warning("Table Delta absente : %s (%s)", name, location)
                continue
            spark.sql(f"CREATE TABLE IF NOT EXISTS {name} USING DELTA LOCATION '{location}'")


def run(settings: Settings) -> None:
    spark = (
        spark_builder(settings)
        .config("spark.hadoop.hive.metastore.uris", settings.hive_metastore_uri)
        .enableHiveSupport()
        .getOrCreate()
    )
    try:
        register_tables(spark, {zone: f"s3a://{zone}/" for zone in TABLES})
    finally:
        spark.stop()
