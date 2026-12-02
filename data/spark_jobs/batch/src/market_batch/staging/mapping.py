"""Projette les enregistrements raw sur les champs métier autorisés en staging."""

from pyspark.sql import Column, DataFrame, Window
from pyspark.sql import functions as F

KAFKA_KEY = ("topic", "partition", "offset")
FILE_KEY = ("_source_file", "_line_no")
SOURCE_COLUMNS = (*KAFKA_KEY, *FILE_KEY)

_LINES = "array<struct<sku:string,quantity:int>>"
_ORDER = f"struct<order_id:string,customer_id:string,total_gbp:string,lines:{_LINES}>"
_SHIPMENT = "struct<shipment_id:string,status:string,hub_id:string,occupancy_delta:int>"


def _scalar(column: Column) -> Column:
    # Le lecteur Spark peut convertir un objet JSON en chaîne pour un champ string.
    # Écarter ces valeurs empêche de recopier leurs champs imbriqués.
    return F.when(~column.rlike(r"^\s*(?:\{|\[)"), column)


def _kafka(raw: DataFrame, event_type: str, payload_type: str, ignored_types: tuple[str, ...] = ()) -> DataFrame:
    event_schema = (
        f"struct<event_id:string,event_type:string,occurred_at:string,schema_version:int,payload:{payload_type}>"
    )
    wrapped = F.from_json(
        F.concat(F.lit('{"event":'), F.col("value"), F.lit("}")),
        f"struct<event:{event_schema},_corrupt_record:string>",
        {
            "columnNameOfCorruptRecord": "_corrupt_record",
            "allowSingleQuotes": "false",
            "allowNonNumericNumbers": "false",
        },
    )
    # Deux délimiteurs distincts permettent de détecter la fin prématurée
    # de l'un des conteneurs, même si Spark ignore le texte qui la suit.
    single_object = F.col("value").rlike(r"(?s)^\s*\{.*\}\s*$") & (
        F.json_array_length(F.concat(F.lit("["), F.col("value"), F.lit("]"))) == 1
    )
    parsed = raw.select(
        *KAFKA_KEY,
        F.lit(None).cast("string").alias("_source_file"),
        F.lit(None).cast("long").alias("_line_no"),
        F.when(single_object & wrapped["_corrupt_record"].isNull(), wrapped["event"]).alias("_event"),
        F.lit("platform").alias("source"),
        F.lit("platform").alias("provenance_kind"),
    )
    if ignored_types:
        # Événements valides d'un autre type sur le même topic (ex. OrderCancelled) : ni rejet ni staging.
        parsed = parsed.filter(~F.coalesce(F.col("_event.event_type").isin(*ignored_types), F.lit(False)))
    envelope_ok = (
        F.col("_event.event_id").rlike(r"(?i)^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
        & (F.col("_event.event_type") == event_type)
        & (F.col("_event.schema_version") == 1)
        & F.col("_event.occurred_at").rlike(r"(?:Z|\+00:00)$")
        & F.col("_event.payload").isNotNull()
    )
    return parsed.withColumn("_malformed_event", ~F.coalesce(envelope_ok, F.lit(False)))


def _demo(raw: DataFrame) -> DataFrame:
    return raw.withColumns(
        {
            "topic": F.lit(None).cast("string"),
            "partition": F.lit(None).cast("int"),
            "offset": F.lit(None).cast("long"),
            "source": F.lit("demo"),
            "provenance_kind": _scalar(F.col("provenance_kind")),
            "_malformed_event": F.lit(False),
        }
    )


def kafka_shipments(raw: DataFrame) -> DataFrame:
    hub_id = F.col("_event.payload.hub_id")
    invalid_hub = hub_id.isNotNull() & _scalar(hub_id).isNull()
    return _kafka(raw, "ShipmentStatusChanged", _SHIPMENT).select(
        *SOURCE_COLUMNS,
        "source",
        "provenance_kind",
        (F.col("_malformed_event") | invalid_hub).alias("_malformed_event"),
        _scalar(F.col("_event.event_id")).alias("event_id"),
        _scalar(F.col("_event.payload.shipment_id")).alias("shipment_id"),
        _scalar(F.col("_event.payload.status")).alias("status"),
        F.try_to_timestamp("_event.occurred_at").alias("occurred_at"),
        _scalar(hub_id).alias("hub_id"),
        F.col("_event.payload.occupancy_delta").alias("occupancy_delta"),
        F.lit(False).alias("_invalid_occupancy"),
    )


def demo_shipments(raw: DataFrame) -> DataFrame:
    occupancy = F.expr("try_cast(occupancy_delta AS int)")
    return _demo(raw).select(
        *SOURCE_COLUMNS,
        "source",
        "provenance_kind",
        "_malformed_event",
        _scalar(F.col("event_id")).alias("event_id"),
        _scalar(F.col("shipment_id")).alias("shipment_id"),
        _scalar(F.col("event_type")).alias("status"),
        F.try_to_timestamp("event_at").alias("occurred_at"),
        _scalar(F.col("hub_id")).alias("hub_id"),
        occupancy.alias("occupancy_delta"),
        (F.col("occupancy_delta").isNotNull() & (F.trim("occupancy_delta") != "") & occupancy.isNull()).alias(
            "_invalid_occupancy"
        ),
    )


def kafka_orders(raw: DataFrame) -> DataFrame:
    return _kafka(raw, "OrderConfirmed", _ORDER, ignored_types=("OrderCancelled",)).select(
        *SOURCE_COLUMNS,
        "source",
        "provenance_kind",
        "_malformed_event",
        _scalar(F.col("_event.payload.order_id")).alias("order_id"),
        _scalar(F.col("_event.payload.customer_id")).alias("customer_id"),
        F.when(
            F.col("_event.payload.total_gbp").rlike(r"^[0-9]+\.[0-9]{2}$"),
            F.expr("try_cast(_event.payload.total_gbp AS decimal(18,2))"),
        ).alias("total_gbp"),
        F.try_to_timestamp("_event.occurred_at").alias("created_at"),
        F.transform(
            "_event.payload.lines",
            lambda line: F.struct(_scalar(line["sku"]).alias("sku"), line["quantity"].alias("quantity")),
        ).alias("lines"),
    )


def demo_orders(raw: DataFrame) -> DataFrame:
    return _demo(raw).select(
        *SOURCE_COLUMNS,
        "source",
        "provenance_kind",
        "_malformed_event",
        _scalar(F.col("order_id")).alias("order_id"),
        _scalar(F.col("customer_id")).alias("customer_id"),
        F.expr("try_cast(merchandise_total_gbp AS decimal(18,2))").alias("total_gbp"),
        F.try_to_timestamp("ordered_at").alias("created_at"),
        F.lit(None).cast(_LINES).alias("lines"),
    )


def kafka_order_items(orders: DataFrame) -> DataFrame:
    return orders.select("order_id", "provenance_kind", "source", F.posexplode("lines").alias("_pos", "_line")).select(
        "order_id",
        (F.col("_pos") + 1).alias("line_no"),
        F.col("_line.sku").alias("sku"),
        F.lit(None).cast("string").alias("product_id"),
        F.lit(None).cast("string").alias("seller_id"),
        F.col("_line.quantity").alias("quantity"),
        F.lit(None).cast("decimal(18,2)").alias("unit_price_gbp"),
        "provenance_kind",
        "source",
    )


def demo_order_items(raw: DataFrame) -> DataFrame:
    order_lines = Window.partitionBy("order_id").orderBy("_source_file", "_line_no")
    return _demo(raw).select(
        *SOURCE_COLUMNS,
        "source",
        "provenance_kind",
        "_malformed_event",
        _scalar(F.col("order_id")).alias("order_id"),
        F.row_number().over(order_lines).alias("line_no"),
        F.lit(None).cast("string").alias("sku"),
        _scalar(F.col("product_id")).alias("product_id"),
        _scalar(F.col("seller_id")).alias("seller_id"),
        F.expr("try_cast(quantity AS int)").alias("quantity"),
        F.expr("try_cast(unit_price_gbp AS decimal(18,2))").alias("unit_price_gbp"),
    )
