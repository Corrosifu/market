"""Fusionne les lignes de commande contrôlées dans la zone curated."""

import logging

from delta.tables import DeltaTable
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from market_batch.common.settings import Settings
from market_batch.common.spark import spark_builder
from market_batch.curated.delta import read_optional_delta

_LOGGER = logging.getLogger(__name__)
_KEYS = ("order_id", "line_no")
_COLUMNS = (*_KEYS, "sku", "quantity", "unit_price_gbp", "provenance_kind")
_CONSTRAINT_PROPERTY = "delta.constraints.quantity_positive"


def _resolve_skus(items: DataFrame, raw_root: str) -> DataFrame:
    platform = items.where(F.col("source") == "platform").select(*_COLUMNS)
    demo = items.where(F.col("source") == "demo")
    if demo.isEmpty():
        return platform

    offers = read_optional_delta(items.sparkSession, f"{raw_root}/demo_offers")
    if offers is None:
        _LOGGER.warning("Lignes de démonstration ignorées en l'absence des offres.")
        return platform

    keys = ["product_id", "seller_id"]
    sku_by_offer = offers.select(*keys, F.col("offer_id").alias("sku")).distinct()
    if not sku_by_offer.groupBy(*keys).count().where(F.col("count") > 1).isEmpty():
        raise ValueError("Plusieurs offres pour un même couple produit-vendeur dans demo_offers.")

    demo_lines = demo.drop("sku").join(sku_by_offer, keys, "left").select(*_COLUMNS)
    return platform.unionByName(demo_lines)


def build_order_lines(
    spark: SparkSession,
    *,
    raw_root: str = "s3a://raw",
    staging_root: str = "s3a://staging",
    curated_root: str = "s3a://curated",
) -> None:
    items = read_optional_delta(spark, f"{staging_root}/order_items")
    if items is None:
        return

    rows = _resolve_skus(items, raw_root)
    path = f"{curated_root}/order_lines"
    if not DeltaTable.isDeltaTable(spark, path):
        # Active le CHECK avant la première insertion de lignes.
        rows.limit(0).write.format("delta").save(path)

    table = DeltaTable.forPath(spark, path)
    properties = table.detail().select("properties").first()
    if properties is None or _CONSTRAINT_PROPERTY not in properties["properties"]:
        identifier = path.replace("`", "``")
        spark.sql(f"ALTER TABLE delta.`{identifier}` ADD CONSTRAINT quantity_positive CHECK (quantity > 0)")

    changed = " OR ".join(f"NOT (stored.{column} <=> incoming.{column})" for column in _COLUMNS if column not in _KEYS)
    (
        table.alias("stored")
        .merge(rows.alias("incoming"), "stored.order_id = incoming.order_id AND stored.line_no = incoming.line_no")
        .whenMatchedUpdateAll(changed)
        .whenNotMatchedInsertAll()
        .execute()
    )


def run(settings: Settings) -> None:
    spark = spark_builder(settings).getOrCreate()
    try:
        build_order_lines(spark)
    finally:
        spark.stop()
