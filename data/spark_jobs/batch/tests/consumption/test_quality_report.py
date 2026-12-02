from pathlib import Path

from market_batch.consumption.quality import write_quality_report
from pyspark.sql import SparkSession


def test_quality_report_counts_failures_per_rule(spark: SparkSession, tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    target = str(tmp_path / "consumption" / "quality_report")
    quarantine = str(staging / "_quarantine" / "order_items")
    spark.range(2).write.format("delta").save(str(staging / "order_items"))
    spark.range(1).write.format("delta").save(str(staging / "shipment_events"))
    spark.createDataFrame(
        [("quantity_positive",), ("quantity_positive",), ("order_item_identity_present",)], "rule string"
    ).write.format("delta").save(quarantine)
    spark.createDataFrame([("malformed_event",)], "rule string").write.format("delta").save(
        str(staging / "_quarantine" / "orders")
    )

    write_quality_report(spark, str(staging), target)
    rows = spark.read.format("delta").load(target).collect()
    assert {(row.dataset, row.rule, row.checked, row.failed) for row in rows} == {
        ("order_items", "order_item_identity_present", 5, 1),
        ("order_items", "quantity_positive", 5, 2),
        ("shipment_events", "shipment_identity_present", 1, 0),
        ("shipment_events", "shipment_timestamp_valid", 1, 0),
        ("shipment_events", "shipment_status_valid", 1, 0),
        ("shipment_events", "shipment_occupancy_delta_valid", 1, 0),
        ("orders", "order_identity_present", 1, 0),
        ("orders", "order_timestamp_valid", 1, 0),
        ("orders", "order_total_valid", 1, 0),
        ("orders", "order_lines_present", 1, 0),
        ("orders", "order_quantities_positive", 1, 0),
        ("orders", "malformed_event", 1, 1),
    }
    assert len(rows) == 12
    assert all(row.run_at is not None and row.run_at == rows[0].run_at for row in rows)

    spark.createDataFrame([("quantity_positive",)], "rule string").write.format("delta").mode("overwrite").save(
        quarantine
    )
    write_quality_report(spark, str(staging), target)
    replay = spark.read.format("delta").load(target)
    assert replay.count() == 12
    assert [(row.checked, row.failed) for row in replay.where("rule = 'quantity_positive'").collect()] == [(3, 1)]
