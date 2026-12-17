"""Preuve du Time Travel Delta sur la table `curated/order_lines`, avec un lac local jetable.

Exécution (image batch en lecture seule, aucun accès à MinIO ni à la pile) :
    docker run --rm --memory 1500m -v <depot>/data/spark_jobs/batch/preuves:/preuves:ro \
        --tmpfs /tmp:rw,exec,mode=1777,size=700m -w /tmp -e HOME=/tmp market-batch:latest python /preuves/time_travel.py

Déroulé : premier chargement (fusion), second chargement (une ligne corrigée, une ligne ajoutée), puis lecture des deux
versions, différence ligne à ligne, historique de la table, refus d'une quantité nulle (contrainte CHECK) et retour
au premier chargement par RESTORE.
"""

import sys
from decimal import Decimal

from delta.tables import DeltaTable
from market_batch.common.settings import Settings
from market_batch.common.spark import spark_builder
from market_batch.curated import build_order_lines
from market_batch.curated.history import read_delta_version
from pyspark.sql import DataFrame, SparkSession

LAC = "/tmp/lac-preuve"  # noqa: S108 -- tmpfs jetable du conteneur de preuve
SCHEMA = (
    "order_id string, line_no int, sku string, product_id string, seller_id string, quantity int, "
    "unit_price_gbp decimal(18,2), provenance_kind string, source string"
)


def titre(texte: str) -> None:
    print(f"\n=== {texte}", flush=True)


def montrer(frame: DataFrame) -> None:
    for row in frame.orderBy("order_id", "line_no").collect():
        print(f"  {row.order_id} ligne {row.line_no} : sku={row.sku} quantité={row.quantity} prix={row.unit_price_gbp}")


def charger(spark: SparkSession, lignes: list[tuple[object, ...]]) -> None:
    (
        spark.createDataFrame(lignes, SCHEMA).write.format("delta").mode("overwrite").option("overwriteSchema", "true")
        .save(f"{LAC}/staging/order_items")
    )
    build_order_lines(spark, raw_root=f"{LAC}/raw", staging_root=f"{LAC}/staging", curated_root=f"{LAC}/curated")


def main() -> int:
    spark = spark_builder(Settings.from_env()).getOrCreate()
    spark.sparkContext.setLogLevel("OFF")
    chemin = f"{LAC}/curated/order_lines"
    base = [
        ("C-1", 1, "SKU-A", "P-A", "S-1", 2, Decimal("10.00"), "synthetic", "platform"),
        ("C-1", 2, "SKU-B", "P-B", "S-1", 1, Decimal("4.50"), "synthetic", "platform"),
    ]
    charger(spark, base)
    charger(spark, [
        ("C-1", 1, "SKU-A", "P-A", "S-1", 3, Decimal("10.00"), "synthetic", "platform"),  # quantité corrigée 2 -> 3
        ("C-1", 2, "SKU-B", "P-B", "S-1", 1, Decimal("4.50"), "synthetic", "platform"),
        ("C-2", 1, "SKU-C", "P-C", "S-2", 1, Decimal("99.90"), "synthetic", "platform"),  # ligne ajoutée
    ])

    titre("Historique de la table (DESCRIBE HISTORY)")
    historique = (
        DeltaTable.forPath(spark, chemin).history().select("version", "timestamp", "operation").orderBy("version")
    )
    for row in historique.collect():
        print(f"  version {row.version} : {row.operation} à {row.timestamp}")

    # La version 0 est la table vide créée avant la contrainte ; le premier chargement est la première fusion.
    fusions = [row.version for row in DeltaTable.forPath(spark, chemin).history().where("operation = 'MERGE'")
               .orderBy("version").collect()]
    initiale = fusions[0]
    v0 = read_delta_version(spark, chemin, initiale)
    courant = spark.read.format("delta").load(chemin)
    titre(f"Premier chargement (versionAsOf={initiale}) : {v0.count()} lignes")
    montrer(v0)
    titre(f"Version courante : {courant.count()} lignes")
    montrer(courant)
    titre(f"Différence : dans la version courante et absentes de la version {initiale} (nouvelles ou modifiées)")
    montrer(courant.exceptAll(v0))
    titre(f"Différence : dans la version {initiale} et absentes de la version courante (anciennes valeurs)")
    montrer(v0.exceptAll(courant))

    titre("Contrainte CHECK quantity > 0 : une quantité nulle est refusée")
    try:
        spark.createDataFrame([("C-9", 1, "SKU-Z", 0, Decimal("1.00"), "synthetic")],
                              "order_id string, line_no int, sku string, quantity int, unit_price_gbp decimal(18,2), "
                              "provenance_kind string").write.format("delta").mode("append").save(chemin)
        print("  ANOMALIE : la quantité 0 a été acceptée")
        return 1
    except Exception as erreur:  # noqa: BLE001 - la cause est affichée, c'est l'objet de la preuve
        motif = next((ligne for ligne in str(erreur).splitlines() if "CHECK" in ligne or "constraint" in ligne.lower()),
                     str(erreur).splitlines()[0])
        print(f"  refusée : {type(erreur).__name__} ({motif.strip()[:200]})")

    titre(f"Retour en arrière : RESTORE à la version {initiale}, l'état courant redevient celui du premier chargement")
    DeltaTable.forPath(spark, chemin).restoreToVersion(initiale)
    restaure = spark.read.format("delta").load(chemin)
    montrer(restaure)
    identique = restaure.exceptAll(v0).isEmpty() and v0.exceptAll(restaure).isEmpty()
    print(f"  identique à la version {initiale} : {identique}")
    for row in DeltaTable.forPath(spark, chemin).history().select("version", "operation").orderBy("version").collect():
        print(f"  version {row.version} : {row.operation}")
    spark.stop()
    return 0 if identique else 1


if __name__ == "__main__":
    sys.exit(main())
