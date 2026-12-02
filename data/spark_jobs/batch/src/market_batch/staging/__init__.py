"""Étape staging du lakehouse Market."""

import logging
from collections.abc import Callable, Sequence

from delta.tables import DeltaTable
from pyspark.errors import AnalysisException
from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from market_batch.common.settings import Settings
from market_batch.common.spark import spark_builder
from market_batch.staging.mapping import (
    SOURCE_COLUMNS,
    demo_order_items,
    demo_orders,
    demo_shipments,
    kafka_order_items,
    kafka_orders,
    kafka_shipments,
)
from market_batch.staging.pseudonyms import pseudonymize
from market_batch.staging.quality import Rule, first_failure, load_rules

_LOGGER = logging.getLogger(__name__)

_SHIPMENTS = ("event_id", "shipment_id", "status", "occurred_at", "hub_id", "occupancy_delta")
_ORDERS = ("order_id", "customer_pseudo_id", "total_gbp", "created_at")
_ITEMS = ("order_id", "line_no", "sku", "product_id", "seller_id", "quantity", "unit_price_gbp")
_PROVENANCE = ("provenance_kind", "source")


def _key(settings: Settings) -> bytes:
    if not settings.pseudonymization_key:
        raise ValueError("PSEUDONYMIZATION_KEY est obligatoire pour staging.")
    if len(settings.pseudonymization_key) < 32 or settings.pseudonymization_key.startswith("change-me"):
        raise ValueError(
            "PSEUDONYMIZATION_KEY est trop courte ou reste à sa valeur d'exemple (32 caractères au moins)."
        )
    try:
        return settings.pseudonymization_key.encode("utf-8")
    except UnicodeError:
        raise ValueError("PSEUDONYMIZATION_KEY doit être encodable en UTF-8.") from None


def _read_sources(
    spark: SparkSession, root: str, sources: Sequence[tuple[str, Callable[[DataFrame], DataFrame]]]
) -> DataFrame | None:
    combined = None
    for table, map_rows in sources:
        path = f"{root}/{table}"
        try:
            raw = spark.read.format("delta").load(path)
        except AnalysisException as error:
            if error.getErrorClass() not in {"PATH_NOT_FOUND", "DELTA_TABLE_NOT_FOUND"}:
                raise
            _LOGGER.warning("Table raw absente, source ignorée : %s", path)
            continue
        mapped = map_rows(raw)
        combined = mapped if combined is None else combined.unionByName(mapped)
    return combined


def _merge(rows: DataFrame, path: str, keys: Sequence[str], *, update: bool) -> None:
    spark = rows.sparkSession
    if not DeltaTable.isDeltaTable(spark, path):
        rows.write.format("delta").save(path)
        return

    match = " AND ".join(f"stored.{key} <=> incoming.{key}" for key in keys)
    merge = DeltaTable.forPath(spark, path).alias("stored").merge(rows.alias("incoming"), match)
    if update:
        changed = " OR ".join(
            f"NOT (stored.{column} <=> incoming.{column})" for column in rows.columns if column not in keys
        )
        merge = merge.whenMatchedUpdateAll(changed)
    merge.whenNotMatchedInsertAll().execute()


def _classify(rows: DataFrame, table: str, rules: Sequence[Rule]) -> DataFrame:
    rejection = F.when(F.col("_malformed_event"), F.lit("malformed_event")).otherwise(
        first_failure([rule for rule in rules if rule.table == table])
    )
    return rows.withColumn("rule", rejection).persist()


def _quarantine(rows: DataFrame, root: str, table: str, payload_columns: Sequence[str]) -> None:
    rejected = rows.where(F.col("rule").isNotNull()).select(
        *SOURCE_COLUMNS,
        F.to_json(F.struct(*payload_columns, *_PROVENANCE), {"ignoreNullFields": "false"}).alias("payload"),
        "rule",
        F.current_timestamp().alias("quarantined_at"),
    )
    _merge(rejected.dropDuplicates(list(SOURCE_COLUMNS)), f"{root}/_quarantine/{table}", SOURCE_COLUMNS, update=False)


def _accepted(rows: DataFrame, keys: Sequence[str]) -> DataFrame:
    # Choix stable en cas de collision, avec priorité aux événements de la plateforme.
    latest = Window.partitionBy(*keys).orderBy(
        F.col("source").desc(), F.col("partition").desc(), F.col("offset").desc(), "_source_file", "_line_no"
    )
    return (
        rows.where(F.col("rule").isNull())
        .withColumn("_rank", F.row_number().over(latest))
        .where(F.col("_rank") == 1)
        .drop("_rank")
    )


def stage(
    spark: SparkSession, settings: Settings, *, raw_root: str = "s3a://raw", staging_root: str = "s3a://staging"
) -> None:
    """Traite les sources raw présentes au moment du lancement."""
    key = _key(settings)
    rules = load_rules()

    shipments = _read_sources(
        spark, raw_root, (("shipments_events", kafka_shipments), ("demo_delivery_events", demo_shipments))
    )
    if shipments is not None:
        classified = _classify(shipments, "shipment_events", rules)
        try:
            _quarantine(classified, staging_root, "shipment_events", _SHIPMENTS)
            accepted = _accepted(classified, ("event_id",)).select(*_SHIPMENTS, *_PROVENANCE)
            _merge(accepted, f"{staging_root}/shipment_events", ("event_id",), update=True)
        finally:
            classified.unpersist()

    demo_items = _read_sources(spark, raw_root, (("demo_order_items", demo_order_items),))
    orders = _read_sources(spark, raw_root, (("orders_events", kafka_orders), ("demo_orders", demo_orders)))
    classified_items = None
    classified_orders = None
    try:
        items = None
        if demo_items is not None:
            classified_items = _classify(demo_items, "order_items", rules)
            _quarantine(classified_items, staging_root, "order_items", _ITEMS)
            items = _accepted(classified_items, ("order_id", "line_no")).select(*_ITEMS, *_PROVENANCE)
        if orders is not None:
            classified_orders = _classify(pseudonymize(orders, key), "orders", rules)
            _quarantine(classified_orders, staging_root, "orders", (*_ORDERS, "lines"))
            accepted_orders = _accepted(classified_orders, ("order_id",))
            _merge(
                accepted_orders.select(*_ORDERS, *_PROVENANCE),
                f"{staging_root}/orders",
                ("order_id",),
                update=True,
            )
            platform_items = kafka_order_items(accepted_orders)
            # Une commande de la plateforme a priorité sur une ligne démo de même clé.
            items = (
                platform_items
                if items is None
                else platform_items.unionByName(
                    items.join(platform_items.select("order_id", "line_no"), ["order_id", "line_no"], "left_anti")
                )
            )
        if items is not None:
            _merge(items, f"{staging_root}/order_items", ("order_id", "line_no"), update=True)
    finally:
        if classified_orders is not None:
            classified_orders.unpersist()
        if classified_items is not None:
            classified_items.unpersist()


def run(settings: Settings) -> None:
    _key(settings)
    spark = spark_builder(settings).getOrCreate()
    try:
        stage(spark, settings)
    finally:
        spark.stop()
