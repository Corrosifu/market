import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from data.demo.dataset import read_catalog
from data.demo.fetch import prepared_dataset
from data.demo.load import run_command
from data.demo.postgres import import_postgres, read_postgres

pytestmark = pytest.mark.live

FOREIGN_EVENT = "c05cdc9f-9f52-4bdd-a2a3-92dfa387e476"
FOREIGN_SHIPMENT = "shipment-outside-demo-live-test"
MANUAL_PLACE = "d0cc4051-acc8-488e-874b-6ec6162ca206"


def postgres(script: str, **variables: str) -> str:
    command = ["docker", "compose", "exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "market",
               "-X", "-qAt", "-v", "ON_ERROR_STOP=1"]
    for name, value in variables.items():
        command.extend(("-v", f"{name}={value}"))
    result = run_command(command, input=script)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def load_ci():
    result = run_command([sys.executable, "-m", "data.demo", "load", "--profile", "ci"])
    assert result.returncode == 0, result.stdout + result.stderr


def outside_occupancy():
    return json.loads(postgres("""
SELECT json_object_agg(hub_id, occupied)
FROM delivery.hub_occupancy JOIN delivery.hubs USING (hub_id)
WHERE provenance_kind IS NULL;
"""))


def test_reload_restores_demo_markers_and_keeps_foreign_markers_and_hub_places(monkeypatch):
    # La CLI écrit en UTF-8 dans le tube que lit run_command, même hors du Makefile.
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
    load_ci()
    demo_event = postgres("""
SELECT event_id FROM delivery.shipment_events WHERE provenance_kind IS NOT NULL
ORDER BY event_id LIMIT 1;
""")
    demo_hub = postgres("""
SELECT hub_id FROM delivery.hubs WHERE provenance_kind IS NOT NULL ORDER BY hub_id LIMIT 1;
""")
    assert demo_event
    assert demo_hub.startswith("HUB_SYN_")
    assert postgres("SELECT occupied FROM delivery.hub_occupancy WHERE hub_id = :'hub';", hub=demo_hub) == "0"
    outside_before = outside_occupancy()
    assert "HUB-TEST-10" in outside_before

    variables = {"event": demo_event, "hub": demo_hub, "foreign_event": FOREIGN_EVENT,
                 "foreign_shipment": FOREIGN_SHIPMENT, "place": MANUAL_PLACE}
    postgres("""
BEGIN;
UPDATE delivery.processed_events SET outcome = 'UNKNOWN_SHIPMENT' WHERE event_id = :'event';
INSERT INTO delivery.processed_events (event_id, shipment_id, outcome)
VALUES (:'foreign_event', :'foreign_shipment', 'REJECTED');
INSERT INTO delivery.hub_manual_places (id, hub_id) VALUES (:'place', :'hub');
COMMIT;
""", **variables)
    try:
        foreign_before = postgres("""
SELECT to_jsonb(p) FROM delivery.processed_events AS p WHERE event_id = :'foreign_event';
""", **variables)
        assert postgres("SELECT outcome FROM delivery.processed_events WHERE event_id = :'event';",
                        **variables) == "UNKNOWN_SHIPMENT"

        load_ci()

        assert postgres("SELECT outcome FROM delivery.processed_events WHERE event_id = :'event';",
                        **variables) == "APPLIED"
        assert postgres("""
SELECT to_jsonb(p) FROM delivery.processed_events AS p WHERE event_id = :'foreign_event';
""", **variables) == foreign_before
        assert postgres("SELECT hub_id FROM delivery.hub_manual_places WHERE id = :'place';", **variables) == demo_hub
        assert postgres("SELECT occupied FROM delivery.hub_occupancy WHERE hub_id = :'hub';", **variables) == "1"
        assert outside_occupancy() == outside_before
    finally:
        postgres("""
BEGIN;
DELETE FROM delivery.processed_events WHERE event_id = :'foreign_event';
UPDATE delivery.processed_events SET outcome = 'APPLIED'
WHERE event_id = :'event' AND outcome = 'UNKNOWN_SHIPMENT';
DELETE FROM delivery.hub_manual_places WHERE id = :'place';
UPDATE delivery.hub_occupancy SET occupied = 0 WHERE hub_id = :'hub';
COMMIT;
""", **variables)


def test_reload_preserves_api_reservation_on_demo_stock(tmp_path: Path) -> None:
    directory = Path(__file__).resolve().parents[1]
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    with prepared_dataset(manifest, directory / ".cache") as package:
        data = read_postgres(package, read_catalog(package, "ci"))

    assert import_postgres(data, tmp_path) == data.counts()
    reservation_id = str(uuid4())
    # Créer une réservation sans provenance et l'imputer aux compteurs du SKU.
    before = postgres("""
BEGIN;
DO $$ BEGIN PERFORM pg_advisory_xact_lock(hashtextextended('inventory:seed', 0)); END $$;
WITH hold AS (
    UPDATE inventory.stock SET available = available - 1, reserved = reserved + 1
    WHERE sku = (
        SELECT sku FROM inventory.stock
        WHERE provenance_kind IS NOT NULL AND available > 0 ORDER BY sku LIMIT 1
    )
    RETURNING sku, product_id, seller_id, hub_id
)
INSERT INTO inventory.stock_reservations
    (reservation_id, order_id, sku, product_id, seller_id, hub_id, quantity, status)
SELECT :'reservation', :'reservation', sku, product_id, seller_id, hub_id, 1, 'RESERVED' FROM hold
RETURNING reservation_id;
COMMIT;
""", reservation=reservation_id)
    assert before == reservation_id
    try:
        reservation_and_stock = """
SELECT to_jsonb(r), s.available, s.reserved, s.provenance_kind
FROM inventory.stock_reservations AS r JOIN inventory.stock AS s USING (sku)
WHERE r.reservation_id = :'reservation';
"""
        state = postgres(reservation_and_stock, reservation=reservation_id)
        assert import_postgres(data, tmp_path) == data.counts()
        assert postgres(reservation_and_stock, reservation=reservation_id) == state
    finally:
        # Retirer uniquement la réservation temporaire et annuler son effet sur les compteurs.
        postgres("""
BEGIN;
DO $$ BEGIN PERFORM pg_advisory_xact_lock(hashtextextended('inventory:seed', 0)); END $$;
WITH test_reservation AS (
    DELETE FROM inventory.stock_reservations WHERE reservation_id = :'reservation' RETURNING sku
)
UPDATE inventory.stock AS s SET available = available + 1, reserved = reserved - 1
FROM test_reservation WHERE s.sku = test_reservation.sku;
COMMIT;
""", reservation=reservation_id)
