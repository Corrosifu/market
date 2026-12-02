from pathlib import Path

from market_batch.curated.history import read_delta_version
from pyspark.sql import SparkSession


def test_earlier_table_version_is_readable(spark: SparkSession, tmp_path: Path) -> None:
    path = str(tmp_path / "history")
    spark.createDataFrame([(2,)], "quantity int").write.format("delta").save(path)
    spark.createDataFrame([(5,)], "quantity int").write.format("delta").mode("overwrite").save(path)

    assert [row.quantity for row in read_delta_version(spark, path, 0).collect()] == [2]
    assert [row.quantity for row in read_delta_version(spark, path, 1).collect()] == [5]
