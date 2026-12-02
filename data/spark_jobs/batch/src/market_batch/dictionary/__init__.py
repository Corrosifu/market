"""Produit le dictionnaire Markdown depuis les schémas des tables Delta."""

import os
from pathlib import Path

from pyspark.sql import SparkSession

from market_batch.common.settings import Settings
from market_batch.common.spark import spark_builder
from market_batch.curated.delta import read_optional_delta

_STAGING_TABLES = ("shipment_events", "orders", "order_items")
_HEADER = """# Dictionnaire de données Market

Ce document est généré à partir des schémas Delta présents au moment de l'exécution.
La zone `raw` conserve les événements Kafka et les fichiers de démonstration bruts
sous accès restreint. Le dictionnaire détaille les tables de `staging`, `curated`
et `consumption`, y compris la quarantaine de staging.

La source réelle du paquet de démonstration est UCI Online Retail II (Chen, 2012),
sous licence CC BY 4.0. [Notice du jeu de données](https://doi.org/10.24432/C5CG6D)

L'identifiant client de `staging.orders` est pseudonymisé par HMAC-SHA256.
"""
_DESCRIPTIONS = {
    "event_id": "Identifiant de l'événement.",
    "shipment_id": "Identifiant de l'expédition.",
    "status": "Statut ou type de l'événement de livraison.",
    "occurred_at": "Instant de l'événement.",
    "hub_id": "Identifiant du hub.",
    "occupancy_delta": "Variation d'occupation lors de l'événement.",
    "provenance_kind": "Provenance portée par la source.",
    "source": "Origine technique (plateforme ou paquet de démonstration).",
    "order_id": "Identifiant de la commande.",
    "customer_pseudo_id": "Identifiant client pseudonymisé en hexadécimal par HMAC-SHA256.",
    "total_gbp": "Montant total de la commande en livres sterling.",
    "created_at": "Instant de création de la commande.",
    "line_no": "Position de la ligne dans la commande, à partir de 1.",
    "sku": "SKU de la plateforme. Dans curated, identifiant de l'offre obtenu pour les lignes démo.",
    "product_id": "Identifiant du produit dans le paquet de démonstration.",
    "seller_id": "Identifiant du vendeur dans le paquet de démonstration.",
    "quantity": "Quantité de la ligne. Curated applique le CHECK `quantity_positive`.",
    "unit_price_gbp": "Prix unitaire en livres sterling, absent pour les événements plateforme.",
    "topic": "Topic Kafka d'origine.",
    "partition": "Partition Kafka d'origine.",
    "offset": "Offset Kafka d'origine.",
    "_source_file": "Chemin du fichier d'origine dans le paquet de démonstration.",
    "_line_no": "Numéro d'enregistrement dans le fichier d'origine.",
    "payload": "Champs projetés de la ligne rejetée, sérialisés en JSON après pseudonymisation.",
    "rule": "Règle de qualité ou motif technique du rejet.",
    "quarantined_at": "Instant de mise en quarantaine.",
    "day": "Date UTC de l'événement.",
    "entered": "Nombre d'événements d'entrée avec une variation de +1.",
    "exited": "Nombre d'événements de sortie avec une variation de -1.",
    "shipments": "Nombre d'expéditions distinctes.",
    "dataset": "Nom de la table staging contrôlée.",
    "checked": "Lignes admises plus lignes rejetées du jeu (même dénominateur pour toutes ses règles).",
    "failed": "Nombre de lignes portant ce premier motif de rejet.",
    "run_at": "Instant de calcul du rapport.",
}


def dictionary_path(settings: Settings) -> Path:
    if out_dir := os.getenv("DICTIONARY_OUT_DIR"):
        return Path(out_dir) / "data-dictionary.md"
    if settings.data_dictionary_path != Settings().data_dictionary_path:
        return settings.data_dictionary_path
    return Path("/out/data-dictionary.md")


def write_dictionary(
    spark: SparkSession,
    output: Path,
    *,
    staging_root: str = "s3a://staging",
    curated_root: str = "s3a://curated",
    consumption_root: str = "s3a://consumption",
) -> None:
    locations = (
        ("staging", staging_root, (*_STAGING_TABLES, *(f"_quarantine/{table}" for table in _STAGING_TABLES))),
        ("curated", curated_root, ("order_lines",)),
        ("consumption", consumption_root, ("hub_daily_stats", "quality_report")),
    )
    lines = [_HEADER]
    for zone, root, tables in locations:
        for table in tables:
            rows = read_optional_delta(spark, f"{root}/{table}")
            if rows is None:
                continue
            lines.extend(
                (
                    f"## `{zone}.{table.replace('/', '.')}`",
                    "",
                    "| Colonne | Type Spark | Description |",
                    "| --- | --- | --- |",
                )
            )
            for field in rows.schema:
                description = _DESCRIPTIONS.get(field.name, "—")
                lines.append(f"| `{field.name}` | `{field.dataType.simpleString()}` | {description} |")
            lines.append("")

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def run(settings: Settings) -> None:
    spark = spark_builder(settings).getOrCreate()
    try:
        write_dictionary(spark, dictionary_path(settings))
    finally:
        spark.stop()
