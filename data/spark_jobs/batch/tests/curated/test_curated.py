from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pytest
from deltalake import DeltaTable, write_deltalake
from deltalake.exceptions import DeltaError
from market_batch.curated import build_order_lines
from pyspark.sql import SparkSession

_ITEMS = (
    "order_id string, line_no int, sku string, product_id string, seller_id string, "
    "quantity int, unit_price_gbp decimal(18,2), provenance_kind string, source string"
)


def test_curated_check_constraint_rejects_non_positive_quantity(spark: SparkSession, tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    staging = tmp_path / "staging"
    curated = tmp_path / "curated"
    source = str(staging / "order_items")
    target = str(curated / "order_lines")
    spark.createDataFrame(
        [("demo-sku", "product", "seller"), ("other-sku", "product", "other-seller")],
        "offer_id string, product_id string, seller_id string",
    ).write.format("delta").save(str(raw / "demo_offers"))
    rows = [
        ("platform-order", 1, "same-sku", None, None, 2, None, "platform", "platform"),
        ("platform-order", 2, "same-sku", None, None, 3, None, "platform", "platform"),
        ("demo-order", 1, None, "product", "seller", 4, Decimal("2.35"), "real", "demo"),
    ]
    spark.createDataFrame(rows, _ITEMS).write.format("delta").save(source)
    build_order_lines(spark, raw_root=str(raw), staging_root=str(staging), curated_root=str(curated))

    rows[0] = ("platform-order", 1, "same-sku", None, None, 5, None, "platform", "platform")
    spark.createDataFrame(rows, _ITEMS).write.format("delta").mode("overwrite").save(source)
    build_order_lines(spark, raw_root=str(raw), staging_root=str(staging), curated_root=str(curated))

    table = DeltaTable(target)
    assert table.metadata().configuration["delta.constraints.quantity_positive"] == "quantity > 0"
    schema = pa.schema(table.schema().to_arrow())
    assert schema.field("unit_price_gbp").nullable
    result = spark.read.format("delta").load(target).orderBy("order_id", "line_no").collect()
    assert [tuple(row) for row in result] == [
        ("demo-order", 1, "demo-sku", 4, Decimal("2.35"), "real"),
        ("platform-order", 1, "same-sku", 5, None, "platform"),
        ("platform-order", 2, "same-sku", 3, None, "platform"),
    ]
    for quantity in (0, -1):
        invalid = pa.Table.from_pylist([{**result[0].asDict(), "quantity": quantity}], schema=schema)
        with pytest.raises(DeltaError, match=r"check constraint `quantity_positive`"):
            write_deltalake(table, invalid, mode="append")
