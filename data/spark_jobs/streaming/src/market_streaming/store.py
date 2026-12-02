from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid5

from psycopg import Connection, Cursor
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb
from pyspark.sql import DataFrame
from pyspark.sql import functions as F

type OpenConnection = Callable[[], Connection[TupleRow]]
type Message = tuple[str, str]

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class BatchStore:
    def __init__(self, connect: OpenConnection, *, window_minutes: int, threshold: Decimal) -> None:
        self._connect = connect
        self._window_minutes = window_minutes
        self._threshold = threshold

    def apply(self, batch: DataFrame) -> None:
        events = batch.select(
            "event_id", "hub_id", F.unix_micros("occurred_at").alias("micros"), "occupancy_delta",
        ).collect()
        if not events:
            return

        with self._connect() as conn, conn.cursor() as cursor:
            inserted = cursor.execute(
                """
                INSERT INTO realtime.ingested_events (event_id, hub_id, occurred_at, occupancy_delta)
                SELECT * FROM unnest(%s::uuid[], %s::text[], %s::timestamptz[], %s::smallint[])
                ON CONFLICT (event_id) DO NOTHING
                RETURNING hub_id, occurred_at, occupancy_delta
                """,
                (
                    [UUID(row.event_id) for row in events],
                    [row.hub_id for row in events],
                    [_EPOCH + timedelta(microseconds=row.micros) for row in events],
                    [row.occupancy_delta for row in events],
                ),
            ).fetchall()
            hub_events = [(hub, occurred_at, delta) for hub, occurred_at, delta in inserted if hub is not None]
            if not hub_events:
                return

            deltas: Counter[str] = Counter()
            for hub, _, delta in hub_events:
                deltas[hub] += delta or 0
            presence: dict[str, int] = dict(cursor.execute(
                """
                INSERT INTO realtime.hub_presence AS presence (hub_id, present, updated_at)
                SELECT hub_id, delta, now()
                FROM unnest(%s::text[], %s::integer[]) AS changed(hub_id, delta)
                ORDER BY hub_id
                ON CONFLICT (hub_id) DO UPDATE
                SET present = presence.present + EXCLUDED.present, updated_at = EXCLUDED.updated_at
                RETURNING hub_id, present
                """,
                (list(deltas), list(deltas.values())),
            ).fetchall())
            capacities: dict[str, int] = dict(cursor.execute(
                "SELECT hub_id, capacity FROM delivery.hub_occupancy WHERE hub_id = ANY(%s) AND capacity > 0",
                (list(presence),),
            ).fetchall())
            if not capacities:
                return
            saturated = {hub: presence[hub] >= self._threshold * capacity for hub, capacity in capacities.items()}

            rows = batch.sparkSession.createDataFrame(
                [event for event in hub_events if event[0] in capacities],
                "hub_id string, occurred_at timestamp, occupancy_delta int",
            )
            windows = (
                rows.groupBy("hub_id", F.window("occurred_at", f"{self._window_minutes} minutes"))
                .agg(
                    F.count(F.when(F.col("occupancy_delta") == 1, 1)).alias("entered"),
                    F.count(F.when(F.col("occupancy_delta") == -1, 1)).alias("exited"),
                )
                .select(
                    "hub_id", F.unix_seconds("window.start").alias("start"), F.unix_seconds("window.end").alias("end"),
                    "entered", "exited",
                )
                .collect()
            )
            cursor.executemany(
                """
                INSERT INTO realtime.hub_occupancy_window AS existing
                    (hub_id, window_start, window_end, entered, exited, occupied, capacity, saturated)
                VALUES (%s, to_timestamp(%s), to_timestamp(%s), %s, %s, %s, %s, %s)
                ON CONFLICT (hub_id, window_start) DO UPDATE
                SET window_end = EXCLUDED.window_end,
                    entered = existing.entered + EXCLUDED.entered,
                    exited = existing.exited + EXCLUDED.exited,
                    occupied = EXCLUDED.occupied, capacity = EXCLUDED.capacity, saturated = EXCLUDED.saturated
                """,
                [
                    (
                        row.hub_id, row.start, row.end,
                        row.entered, row.exited, presence[row.hub_id], capacities[row.hub_id], saturated[row.hub_id],
                    )
                    for row in windows
                ],
            )
            self._enqueue_crossings(cursor, presence, capacities, saturated)

    def _enqueue_crossings(
        self,
        cursor: Cursor[TupleRow],
        presence: dict[str, int],
        capacities: dict[str, int],
        saturated: dict[str, bool],
    ) -> None:
        changed = cursor.execute(
            """
            INSERT INTO realtime.hub_alert_state AS state (hub_id, saturated, crossings)
            SELECT hub_id, saturated, saturated::int
            FROM unnest(%s::text[], %s::boolean[]) AS latest(hub_id, saturated)
            ON CONFLICT (hub_id) DO UPDATE
            SET saturated = EXCLUDED.saturated, crossings = state.crossings + EXCLUDED.saturated::int
            WHERE state.saturated IS DISTINCT FROM EXCLUDED.saturated
            RETURNING hub_id, saturated, crossings
            """,
            (list(saturated), list(saturated.values())),
        ).fetchall()
        for hub, is_saturated, crossing in changed:
            if is_saturated:
                event_id = uuid5(NAMESPACE_URL, f"market:hub-alert:{hub}:{crossing}")
                alert = {
                    "event_id": str(event_id),
                    "event_type": "HubSaturationAlert",
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "schema_version": 1,
                    "payload": {
                        "hub_id": hub,
                        "occupancy": presence[hub] / capacities[hub],
                        "threshold": float(self._threshold),
                        "present": presence[hub],
                        "capacity": capacities[hub],
                    },
                }
                cursor.execute(
                    "INSERT INTO realtime.alert_outbox (event_id, hub_id, payload) VALUES (%s, %s, %s)",
                    (event_id, hub, Jsonb(alert)),
                )

    def publish_pending(self, publish: Callable[[list[Message]], None]) -> None:
        with self._connect() as conn:
            pending = conn.execute(
                """
                SELECT event_id, hub_id, payload::text FROM realtime.alert_outbox
                WHERE published_at IS NULL ORDER BY created_at, event_id
                FOR UPDATE
                """,
            ).fetchall()
            if pending:
                publish([(hub, value) for _, hub, value in pending])
                conn.execute(
                    "UPDATE realtime.alert_outbox SET published_at = now() WHERE event_id = ANY(%s)",
                    ([event_id for event_id, _, _ in pending],),
                )
