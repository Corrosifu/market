"""Agrégats quotidiens d'expédition par hub et provenance."""

from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from market_batch.curated.delta import read_optional_delta


def write_hub_daily_stats(spark: SparkSession, source: str, target: str) -> None:
    shipments = read_optional_delta(spark, source)
    if shipments is None:
        return

    # occurred_at est un instant. Les jours depuis l'époque Unix donnent la date UTC.
    day = F.date_from_unix_date(F.floor(F.unix_seconds("occurred_at") / 86_400).cast("int"))
    totals = (
        shipments.groupBy("hub_id", day.alias("day"), "provenance_kind")
        .agg(
            F.count_if(F.col("occupancy_delta") == 1).alias("entered"),
            F.count_if(F.col("occupancy_delta") == -1).alias("exited"),
            F.count_distinct("shipment_id").alias("shipments"),
        )
        .select("hub_id", "day", "entered", "exited", "shipments", "provenance_kind")
    )
    totals.write.format("delta").mode("overwrite").save(target)
