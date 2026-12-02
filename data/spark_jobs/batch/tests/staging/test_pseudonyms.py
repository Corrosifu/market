import hmac
from pathlib import Path

from market_batch.staging.pseudonyms import pseudonymize
from pyspark.sql import SparkSession


def test_hmac_pseudo_id_matches_standard_hmac_for_short_and_long_keys(spark: SparkSession, tmp_path: Path) -> None:
    identifiers = ["client-é", "client-2", "client-é"]
    incoming = spark.createDataFrame([(identifier,) for identifier in identifiers], "customer_id string")
    for size in (12, 80):
        # Vecteurs publics déterministes, sans clé de déploiement.
        vector = bytes(range(size))
        destination = (tmp_path / str(size)).as_uri()
        pseudonymize(incoming, vector).write.format("delta").save(destination)
        actual = spark.read.format("delta").load(destination)
        assert actual.columns == ["customer_pseudo_id"]
        assert sorted(row.customer_pseudo_id for row in actual.collect()) == sorted(
            hmac.digest(vector, identifier.encode(), "sha256").hex() for identifier in identifiers
        )
