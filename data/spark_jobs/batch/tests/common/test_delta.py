import os
from pathlib import Path
from uuid import uuid4

import pytest
from deltalake import DeltaTable
from pyspark.sql import SparkSession


def test_spark_writes_delta_with_check(spark: SparkSession, tmp_path: Path) -> None:
    path = str(tmp_path / "order_lines")
    spark.createDataFrame([(2,)], "quantity long").write.format("delta").save(path)
    spark.sql(f"ALTER TABLE delta.`{path}` ADD CONSTRAINT quantity_positive CHECK (quantity > 0)")

    table = DeltaTable(path)
    assert table.metadata().configuration["delta.constraints.quantity_positive"] == "quantity > 0"
    assert table.to_pyarrow_table().to_pylist() == [{"quantity": 2}]


@pytest.mark.live  # nécessite un MinIO (S3_ENDPOINT) ; hors de la phase unitaire de la porte
def test_spark_writes_delta_with_check_to_minio(spark: SparkSession) -> None:
    table_key = f"s501_compatibility_{uuid4().hex}"
    path = f"s3a://curated/{table_key}"
    spark.createDataFrame([(2,)], "quantity long").write.format("delta").save(path)
    spark.sql(f"ALTER TABLE delta.`{path}` ADD CONSTRAINT quantity_positive CHECK (quantity > 0)")

    table = DeltaTable(
        f"s3://curated/{table_key}",
        storage_options={
            "AWS_ENDPOINT_URL": os.environ["S3_ENDPOINT"],
            "AWS_ALLOW_HTTP": "true",
            "AWS_REGION": "us-east-1",
        },
    )
    assert table.metadata().configuration["delta.constraints.quantity_positive"] == "quantity > 0"
    assert table.to_pyarrow_table().to_pylist() == [{"quantity": 2}]
