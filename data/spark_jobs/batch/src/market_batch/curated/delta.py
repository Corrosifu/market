"""Lectures Delta partagées par les zones de sortie du batch."""

import logging

from pyspark.errors import AnalysisException
from pyspark.sql import DataFrame, SparkSession

_LOGGER = logging.getLogger(__name__)


def read_optional_delta(spark: SparkSession, path: str) -> DataFrame | None:
    """Ignore une source dont le chemin ou la table Delta est absent."""
    try:
        return spark.read.format("delta").load(path)
    except AnalysisException as error:
        if error.getErrorClass() not in {"PATH_NOT_FOUND", "DELTA_TABLE_NOT_FOUND"}:
            raise
        _LOGGER.warning("Table Delta absente, source ignorée : %s", path)
        return None
