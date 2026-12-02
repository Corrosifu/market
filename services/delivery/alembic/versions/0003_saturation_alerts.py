"""Historique des alertes et accès du calcul temps réel à la capacité."""
from alembic import op

revision = "delivery_0003"
down_revision = "delivery_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE delivery.processed_alerts (
        event_id UUID PRIMARY KEY,
        hub_id TEXT NOT NULL,
        processed_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""")
    op.execute("GRANT USAGE ON SCHEMA delivery TO realtime_svc")
    op.execute("GRANT SELECT (hub_id, capacity) ON delivery.hub_occupancy TO realtime_svc")


def downgrade() -> None:
    op.execute("REVOKE SELECT (hub_id, capacity) ON delivery.hub_occupancy FROM realtime_svc")
    op.execute("REVOKE USAGE ON SCHEMA delivery FROM realtime_svc")
    op.execute("DROP TABLE delivery.processed_alerts")
