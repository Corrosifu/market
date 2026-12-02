"""État de livraison et historique partitionné ; dédoublonnage global séparé."""
from alembic import op

revision = "delivery_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE delivery.hubs (
        hub_id TEXT PRIMARY KEY, name TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('REGIONAL', 'LOCAL')),
        assignable BOOLEAN NOT NULL DEFAULT true, provenance_kind TEXT NULL
    )""")
    op.execute("""CREATE TABLE delivery.hub_occupancy (
        hub_id TEXT PRIMARY KEY REFERENCES delivery.hubs(hub_id), capacity INTEGER NOT NULL CHECK (capacity > 0),
        occupied INTEGER NOT NULL CHECK (occupied >= 0) CHECK (occupied <= capacity),
        status TEXT NOT NULL DEFAULT 'OPEN', updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""")
    op.execute("""CREATE TABLE delivery.hub_links (
        hub_id TEXT NOT NULL REFERENCES delivery.hubs(hub_id),
        neighbour_hub_id TEXT NOT NULL REFERENCES delivery.hubs(hub_id), PRIMARY KEY (hub_id, neighbour_hub_id)
    )""")
    op.execute("""CREATE TABLE delivery.hub_manual_places (
        id UUID PRIMARY KEY, hub_id TEXT NOT NULL REFERENCES delivery.hubs(hub_id),
        taken_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""")
    op.execute("CREATE INDEX manual_places_hub ON delivery.hub_manual_places (hub_id)")
    op.execute("""CREATE TABLE delivery.shipments (
        id TEXT PRIMARY KEY, order_id TEXT NOT NULL, customer_id TEXT NOT NULL, seller_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('CREATED', 'PICKING', 'PACKED', 'HANDED_TO_CARRIER', 'IN_TRANSIT',
            'AT_HUB', 'OUT_FOR_DELIVERY', 'DELIVERED', 'FAILED_ATTEMPT', 'RETURNED')),
        hub_id TEXT NULL REFERENCES delivery.hubs(hub_id), origin_hub_id TEXT NULL,
        carrier_id TEXT NULL, tracking_number TEXT NULL, created_at TIMESTAMPTZ NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL, provenance_kind TEXT NULL, request_fingerprint TEXT NULL,
        UNIQUE (order_id, seller_id)
    )""")
    op.execute("""CREATE TABLE delivery.shipment_items (
        shipment_id TEXT NOT NULL REFERENCES delivery.shipments(id), sku TEXT NULL, order_item_id TEXT NULL,
        quantity INTEGER NOT NULL CHECK (quantity > 0), provenance_kind TEXT NULL
    )""")
    op.execute("CREATE INDEX shipment_items_shipment ON delivery.shipment_items (shipment_id)")
    op.execute("""CREATE TABLE delivery.shipment_events (
        event_id UUID NOT NULL, shipment_id TEXT NOT NULL REFERENCES delivery.shipments(id),
        status TEXT NOT NULL CHECK (status IN ('CREATED', 'PICKING', 'PACKED', 'HANDED_TO_CARRIER', 'IN_TRANSIT',
            'AT_HUB', 'OUT_FOR_DELIVERY', 'DELIVERED', 'FAILED_ATTEMPT', 'RETURNED')),
        occurred_at TIMESTAMPTZ NOT NULL, hub_id TEXT NULL, occupancy_delta SMALLINT NULL,
        source_event_id TEXT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now(), provenance_kind TEXT NULL,
        application_order BIGINT GENERATED ALWAYS AS IDENTITY,
        PRIMARY KEY (event_id, occurred_at)
    ) PARTITION BY RANGE (occurred_at)""")
    for year in (2026, 2027):
        for month in range(1, 13):
            next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
            op.execute(f"""CREATE TABLE delivery.shipment_events_{year}_{month:02d}
                PARTITION OF delivery.shipment_events
                FOR VALUES FROM ('{year}-{month:02d}-01') TO ('{next_year}-{next_month:02d}-01')""")
    op.execute("CREATE TABLE delivery.shipment_events_default PARTITION OF delivery.shipment_events DEFAULT")
    op.execute("""CREATE TABLE delivery.processed_events (
        event_id UUID PRIMARY KEY, shipment_id TEXT NOT NULL,
        outcome TEXT NOT NULL CHECK (outcome IN ('APPLIED', 'REJECTED', 'UNKNOWN_SHIPMENT')),
        processed_at TIMESTAMPTZ NOT NULL DEFAULT now(), response_code INTEGER NULL, response_body JSONB NULL
    )""")


def downgrade() -> None:
    for table in ("processed_events", "shipment_events", "shipment_items", "shipments",
                  "hub_manual_places", "hub_links", "hub_occupancy", "hubs"):
        op.execute(f"DROP TABLE delivery.{table}")
