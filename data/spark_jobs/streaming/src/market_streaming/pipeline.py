from collections.abc import Callable

from pyspark.sql import DataFrame
from pyspark.sql import functions as F
from pyspark.sql.streaming.query import StreamingQuery
from pyspark.sql.types import IntegerType, StringType, StructType, TimestampType

VALIDATION_METRIC = "message_validation"
_UUID = r"(?i)\A[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\z"
_SCHEMA = (
    StructType()
    .add("event_id", StringType())
    .add("event_type", StringType())
    .add("occurred_at", TimestampType())
    .add("payload", StructType().add("hub_id", StringType()).add("occupancy_delta", IntegerType()))
    .add("_malformed", StringType())
)


def start_query(
    source: DataFrame,
    consume: Callable[[DataFrame, int], None],
    checkpoint_dir: str,
    *,
    watermark_minutes: int,
    max_future_minutes: int,
    available_now: bool = False,
) -> StreamingQuery:
    parsed = source.select(F.from_json(
        F.col("value").cast("string"), _SCHEMA,
        {"allowSingleQuotes": "false", "columnNameOfCorruptRecord": "_malformed"},
    ).alias("event"))
    delta = F.col("event.payload.occupancy_delta")
    hub_id = F.col("event.payload.hub_id")
    occurred_at = F.col("event.occurred_at")
    latest_allowed = F.current_timestamp() + F.make_interval(mins=F.lit(max_future_minutes))
    valid = (
        F.col("event.event_id").rlike(_UUID)
        & (F.col("event.event_type") == "ShipmentStatusChanged")
        & (occurred_at <= latest_allowed)
        & F.year(occurred_at).between(1, 9999)
        & F.col("event.payload").isNotNull()
        & F.col("event._malformed").isNull()
        & (delta.isNull() | delta.isin(-1, 0, 1))
        & (hub_id.isNull() | (F.octet_length(hub_id).between(1, 64) & (F.instr(hub_id, chr(0)) == 0)))
    )
    classified = parsed.withColumn("valid", F.coalesce(valid, F.lit(False))).observe(
        VALIDATION_METRIC,
        F.count(F.when(~F.col("valid"), 1)).alias("malformed_rows"),
    )
    events = (
        classified.where("valid")
        .select(
            F.lower("event.event_id").alias("event_id"),
            occurred_at.alias("occurred_at"),
            hub_id.alias("hub_id"),
            delta.alias("occupancy_delta"),
        )
        .withWatermark("occurred_at", f"{watermark_minutes} minutes")
        .dropDuplicatesWithinWatermark(["event_id"])
    )
    writer = events.writeStream.foreachBatch(consume).option("checkpointLocation", checkpoint_dir)
    if available_now:
        writer = writer.trigger(availableNow=True)
    return writer.start()
