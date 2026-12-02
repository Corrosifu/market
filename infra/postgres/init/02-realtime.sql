BEGIN;
SET LOCAL ROLE realtime_svc;

CREATE TABLE realtime.ingested_events (
    event_id UUID PRIMARY KEY,
    hub_id TEXT CHECK (octet_length(hub_id) <= 64),
    occurred_at TIMESTAMPTZ NOT NULL,
    occupancy_delta SMALLINT CHECK (occupancy_delta IN (-1, 0, 1)),
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE realtime.hub_presence (
    hub_id TEXT PRIMARY KEY CHECK (octet_length(hub_id) <= 64),
    present INTEGER NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE realtime.hub_occupancy_window (
    hub_id TEXT CHECK (octet_length(hub_id) <= 64),
    window_start TIMESTAMPTZ,
    window_end TIMESTAMPTZ NOT NULL,
    entered INTEGER NOT NULL,
    exited INTEGER NOT NULL,
    occupied INTEGER NOT NULL,
    capacity INTEGER NOT NULL,
    saturated BOOLEAN NOT NULL,
    PRIMARY KEY (hub_id, window_start)
);

CREATE TABLE realtime.hub_alert_state (
    hub_id TEXT PRIMARY KEY CHECK (octet_length(hub_id) <= 64),
    saturated BOOLEAN NOT NULL,
    crossings INTEGER NOT NULL
);

CREATE TABLE realtime.alert_outbox (
    event_id UUID PRIMARY KEY,
    hub_id TEXT NOT NULL CHECK (octet_length(hub_id) <= 64),
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ
);

CREATE INDEX alert_outbox_pending ON realtime.alert_outbox (created_at, event_id) WHERE published_at IS NULL;

CREATE TABLE realtime.stream_progress (
    batch_id BIGINT PRIMARY KEY,
    recorded_at TIMESTAMPTZ NOT NULL,
    input_rows BIGINT NOT NULL,
    input_rows_per_second DOUBLE PRECISION,
    processed_rows_per_second DOUBLE PRECISION,
    batch_duration_ms BIGINT,
    kafka_lag BIGINT,
    malformed_rows BIGINT NOT NULL DEFAULT 0
);

COMMIT;
