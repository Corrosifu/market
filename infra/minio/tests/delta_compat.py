"""Essai de compatibilité Delta/S3A avec une identité MinIO donnée (lancé par matrice-droits.sh).

Rejoue, avec la configuration Spark réelle des jobs batch (market_batch.common.spark), les opérations
Delta qui touchent le stockage : écriture, ajout, suppression de lignes, OPTIMIZE, VACUUM (suppression
physique de fichiers), lecture. Chaque étape affiche une ligne « ETAPE|nom|OK » ou « ETAPE|nom|ECHEC|cause ».
"""

import sys

from delta.tables import DeltaTable
from market_batch.common.settings import Settings
from market_batch.common.spark import spark_builder
from pyspark.sql import SparkSession


def cause(error: Exception) -> str:
    texte = str(error).replace("\n", " ").replace("|", "/")
    for marqueur in ("AccessDenied", "Access Denied", "403", "Forbidden"):
        if marqueur.lower() in texte.lower():
            return f"{type(error).__name__} ({marqueur})"
    racine = texte.rsplit("Caused by:", 1)[-1].strip() if "Caused by:" in texte else texte
    return f"{type(error).__name__}: {racine[:260]}"


def etape(nom: str, action) -> None:
    try:
        action()
    except Exception as error:  # noqa: BLE001 - on rapporte toutes les causes, sans interrompre l'essai
        print(f"ETAPE|{nom}|ECHEC|{cause(error)}", flush=True)
    else:
        print(f"ETAPE|{nom}|OK", flush=True)


def main(prefixe: str) -> int:
    spark: SparkSession = (
        spark_builder(Settings.from_env())
        .config("spark.databricks.delta.retentionDurationCheck.enabled", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("OFF")
    staging = f"s3a://staging/{prefixe}/table"
    curated = f"s3a://curated/{prefixe}/table"
    consumption = f"s3a://consumption/{prefixe}/table"

    def ecrire(chemin: str, mode: str, debut: int) -> None:
        spark.range(debut, debut + 100).write.format("delta").mode(mode).save(chemin)

    etape("lire raw (JSON brut)", lambda: spark.read.text("s3a://raw/commande_brute.txt").count())
    etape("écrire raw refusé", lambda: ecrire(f"s3a://raw/{prefixe}/interdit", "overwrite", 0))
    etape("Delta staging : créer", lambda: ecrire(staging, "overwrite", 0))
    etape("Delta staging : ajouter", lambda: ecrire(staging, "append", 100))
    etape("Delta staging : DELETE lignes", lambda: DeltaTable.forPath(spark, staging).delete("id < 50"))
    etape("Delta staging : OPTIMIZE", lambda: spark.sql(f"OPTIMIZE delta.`{staging}`").collect())
    etape("Delta staging : VACUUM 0 h", lambda: spark.sql(f"VACUUM delta.`{staging}` RETAIN 0 HOURS").collect())
    etape("Delta staging : relire", lambda: spark.read.format("delta").load(staging).count())
    etape("Delta curated : créer", lambda: ecrire(curated, "overwrite", 0))
    etape("Delta consumption : créer", lambda: ecrire(consumption, "overwrite", 0))
    etape("Delta consumption : réécrire (overwrite)", lambda: ecrire(consumption, "overwrite", 1000))
    spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "ec1"))
