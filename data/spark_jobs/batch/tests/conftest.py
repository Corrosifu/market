from collections.abc import Iterator

import pytest
from market_batch.common.settings import Settings
from market_batch.common.spark import spark_builder
from pyspark.sql import SparkSession


@pytest.fixture(scope="session")
def spark() -> Iterator[SparkSession]:
    session = spark_builder(Settings.from_env()).getOrCreate()
    try:
        yield session
    finally:
        session.stop()
