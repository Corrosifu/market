from pathlib import Path

import pytest
from market_batch.common.settings import Settings
from market_batch.dictionary import dictionary_path, write_dictionary
from pyspark.sql import SparkSession


def test_data_dictionary_lists_every_declared_table_and_column(
    spark: SparkSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    roots = {zone: str(tmp_path / zone) for zone in ("staging", "curated", "consumption")}
    schemas = {
        "staging.shipment_events": "event_id string, created_at timestamp",
        "staging.orders": "order_id string, customer_pseudo_id string, total_gbp decimal(18,2)",
        "staging.order_items": "order_id string, line_no int, extra_field bigint",
        "curated.order_lines": "order_id string, line_no int, sku string, quantity int",
        "consumption.hub_daily_stats": "day date, entered bigint, exited bigint, shipments bigint",
        "consumption.quality_report": "dataset string, rule string, run_at timestamp",
    }
    for table in ("shipment_events", "orders", "order_items"):
        schemas[f"staging._quarantine.{table}"] = "rule string, payload string"
    for name, ddl in schemas.items():
        zone, _, table = name.partition(".")
        spark.createDataFrame([], ddl).write.format("delta").save(f"{roots[zone]}/{table.replace('.', '/')}")

    monkeypatch.delenv("DICTIONARY_OUT_DIR", raising=False)
    assert dictionary_path(Settings()) == Path("/out/data-dictionary.md")
    settings = Settings(data_dictionary_path=tmp_path / "configured" / "data-dictionary.md")
    assert dictionary_path(settings) == settings.data_dictionary_path
    monkeypatch.setenv("DICTIONARY_OUT_DIR", str(tmp_path / "out"))
    output = dictionary_path(settings)
    assert output == tmp_path / "out" / "data-dictionary.md"
    write_dictionary(
        spark,
        output,
        staging_root=roots["staging"],
        curated_root=roots["curated"],
        consumption_root=roots["consumption"],
    )
    document = output.read_text(encoding="utf-8")
    assert "UCI Online Retail II (Chen, 2012)" in document
    assert "CC BY 4.0" in document
    assert "pseudonymisé" in document
    for name, ddl in schemas.items():
        section = document.split(f"## `{name}`\n", 1)[1].split("\n## ", 1)[0]
        schema = spark.createDataFrame([], ddl).schema
        for field in schema:
            assert f"| `{field.name}` | `{field.dataType.simpleString()}` |" in section
