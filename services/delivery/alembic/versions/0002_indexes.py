"""Index des deux requêtes mesurées dans les plans d'exécution."""
from alembic import op

revision = "delivery_0002"
down_revision = "delivery_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE INDEX shipment_hub_held ON delivery.shipments (hub_id)
        WHERE status NOT IN ('DELIVERED', 'RETURNED')""")
    op.execute("""CREATE INDEX shipment_event_history ON delivery.shipment_events
        (shipment_id, occurred_at, application_order)""")


def downgrade() -> None:
    op.execute("DROP INDEX delivery.shipment_event_history")
    op.execute("DROP INDEX delivery.shipment_hub_held")
