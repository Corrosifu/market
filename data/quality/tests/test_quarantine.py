import json
from pathlib import Path

from market_batch.common.settings import Settings
from market_batch.staging import stage
from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from data.spark_jobs.batch.tests.conftest import spark as spark


def test_failing_row_goes_to_quarantine_with_rule_name(spark: SparkSession, tmp_path: Path) -> None:
    raw_root = (tmp_path / "raw").as_uri()
    staging_root = (tmp_path / "staging").as_uri()
    spark.createDataFrame(
        [(-2, 8), (2, 9)],
        "quantity int, _line_no long",
    ).select(
        F.lit("demo-order").alias("order_id"),
        F.lit("demo-product").alias("product_id"),
        F.lit("demo-seller").alias("seller_id"),
        F.col("quantity").cast("string").alias("quantity"),
        F.lit("1.20").alias("unit_price_gbp"),
        F.lit("real").alias("provenance_kind"),
        F.lit("tables/order_items.csv").alias("_source_file"),
        "_line_no",
    ).write.format("delta").save(f"{raw_root}/demo_order_items")

    stage(spark, Settings(pseudonymization_key=chr(0x42) * 40), raw_root=raw_root, staging_root=staging_root)
    accepted = spark.read.format("delta").load(f"{staging_root}/order_items")
    assert [tuple(row) for row in accepted.select("line_no", "quantity").collect()] == [(2, 2)]
    rejected = spark.read.format("delta").load(f"{staging_root}/_quarantine/order_items").collect()
    assert len(rejected) == 1
    assert rejected[0].rule == "quantity_positive"
    assert rejected[0]._line_no == 8
    assert json.loads(rejected[0].payload)["quantity"] == -2
