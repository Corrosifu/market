"""Promesses de livraison versionnées, en ajout seul."""
from alembic import op

revision = "delivery_0004"
down_revision = "delivery_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE delivery.promises (
        shipment_id TEXT NOT NULL REFERENCES delivery.shipments(id) ON DELETE CASCADE,
        version INTEGER NOT NULL CHECK (version >= 1),
        promised_from TIMESTAMPTZ NOT NULL,
        promised_to TIMESTAMPTZ NOT NULL CHECK (promised_to >= promised_from),
        basis_n INTEGER NOT NULL CHECK (basis_n > 0),
        reason TEXT NOT NULL CHECK (reason IN ('INITIAL', 'HUB_SATURATED')),
        source_event_id UUID,
        made_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (shipment_id, version),
        UNIQUE (shipment_id, source_event_id),
        CHECK ((version = 1) = (reason = 'INITIAL')),
        CHECK ((reason = 'INITIAL') = (source_event_id IS NULL))
    )""")
    op.execute("""CREATE FUNCTION delivery.reject_promise_update() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Les promesses de livraison sont en ajout seul';
        END;
        $$""")
    op.execute("REVOKE EXECUTE ON FUNCTION delivery.reject_promise_update() FROM PUBLIC")
    op.execute("""CREATE TRIGGER promises_append_only BEFORE UPDATE ON delivery.promises
        FOR EACH ROW EXECUTE FUNCTION delivery.reject_promise_update()""")


def downgrade() -> None:
    op.execute("DROP TABLE delivery.promises")
    op.execute("DROP FUNCTION delivery.reject_promise_update()")
