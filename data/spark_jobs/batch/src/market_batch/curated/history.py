"""Lecture des versions conservées d'une table Delta."""

from pyspark.sql import DataFrame, SparkSession


def read_delta_version(spark: SparkSession, path: str, version: int) -> DataFrame:
    """Lit une version conservée dans l'historique Delta de la table."""
    return spark.read.format("delta").option("versionAsOf", version).load(path)
