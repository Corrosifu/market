import logging
from pathlib import Path

import pytest
from market_batch.catalog import register_tables
from pyspark.sql import SparkSession


def test_registers_existing_delta_tables_and_skips_missing_tables(
    spark: SparkSession, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    zones = {zone: (tmp_path / zone).as_uri() for zone in ("staging", "curated", "consumption")}
    spark.createDataFrame([("order-1",)], ["order_id"]).write.format("delta").save(f"{zones['staging']}/orders")
    (tmp_path / "curated" / "order_lines").mkdir(parents=True)

    try:
        with caplog.at_level(logging.WARNING, logger="market_batch.catalog"):
            register_tables(spark, zones)
            register_tables(spark, zones)

        assert [row.tableName for row in spark.sql("SHOW TABLES IN staging").collect()] == ["orders"]
        assert spark.sql("SELECT order_id FROM staging.orders").first() == ("order-1",)
        assert spark.sql("SHOW TABLES IN curated").count() == 0
        assert spark.sql("SHOW TABLES IN consumption").count() == 0
        assert "curated.order_lines" in caplog.text
        assert "consumption.hub_daily_stats" in caplog.text
    finally:
        for zone in zones:
            spark.sql(f"DROP DATABASE IF EXISTS {zone} CASCADE")

    assert spark.read.format("delta").load(f"{zones['staging']}/orders").first() == ("order-1",)
