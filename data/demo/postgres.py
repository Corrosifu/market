"""État final PostgreSQL du paquet v3, sans appel aux services métier."""
import csv
import io
import json
import subprocess
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from data.demo.dataset import CatalogData, csv_rows, utc_timestamp
from data.demo.delivery import Row, read_delivery
from data.demo.errors import DatasetError

BinaryRunner = Callable[..., subprocess.CompletedProcess[bytes]]
# Ordre de suppression des enfants ; seules ces constantes deviennent du SQL.
TABLES = {
    "inventory_movements": ("inventory.inventory_movements", (
        "movement_id", "sku", "product_id", "seller_id", "hub_id", "order_item_id", "movement_type",
        "quantity_delta", "occurred_at", "provenance_kind")),
    "stock_reservations": ("inventory.stock_reservations", (
        "reservation_id", "order_id", "sku", "product_id", "seller_id", "hub_id", "quantity", "status",
        "created_at", "provenance_kind")),
    "inventory": ("inventory.stock", (
        "sku", "available", "reserved", "on_hand", "product_id", "seller_id", "hub_id", "updated_at",
        "provenance_kind")),
    "order_items": ("orders.order_lines", (
        "id", "order_id", "sku", "quantity", "unit_price_gbp", "product_id", "seller_id", "provenance_kind")),
    "orders": ("orders.orders", (
        "id", "ordered_at", "customer_id", "status", "historical_status", "currency", "total_gbp", "provenance_kind")),
    "payments": ("payment.payments", (
        "payment_id", "order_id", "shipment_id", "payment_type", "method", "amount_gbp", "currency", "status",
        "created_at", "provenance_kind")),
}
DELIVERY_TABLES = {
    "shipment_events": ("delivery.shipment_events", (
        "event_id", "shipment_id", "status", "occurred_at", "hub_id", "occupancy_delta", "source_event_id",
        "provenance_kind")),
    "shipment_items": ("delivery.shipment_items", ("shipment_id", "sku", "order_item_id", "quantity",
                                                   "provenance_kind")),
    "shipments": ("delivery.shipments", (
        "id", "order_id", "customer_id", "seller_id", "status", "hub_id", "origin_hub_id", "carrier_id",
        "tracking_number", "created_at", "updated_at", "provenance_kind")),
}
HUB_COLUMNS = ("hub_id", "name", "kind", "assignable", "provenance_kind")
OCCUPANCY_COLUMNS = ("hub_id", "capacity", "occupied")
COUNTED_TABLES = TABLES | DELIVERY_TABLES | {"hubs": ("delivery.hubs", HUB_COLUMNS)}
REQUIRED_TABLES = tuple(table for table, _ in COUNTED_TABLES.values()) + (
    "delivery.hub_occupancy", "delivery.hub_manual_places", "delivery.processed_events")
# Parents à conserver en place et références à protéger lors du retrait d'un ancien profil.
PARENTS = {
    "inventory": (("sku",), (
        ("inventory.stock_reservations", "ref.sku = target.sku"),
        ("inventory.inventory_movements", "ref.sku = target.sku"),
        ("orders.order_lines", "ref.sku = target.sku"),
        ("delivery.shipment_items", "ref.sku = target.sku"),
    )),
    "orders": (("id", "ordered_at"), (
        ("orders.saga_instances", "ref.order_id = target.id AND ref.ordered_at = target.ordered_at"),
        ("orders.order_lines", "ref.order_id = target.id"),
    )),
    "shipments": (("id",), (
        ("delivery.shipment_items", "ref.shipment_id = target.id"),
        ("delivery.shipment_events", "ref.shipment_id = target.id"),
    )),
}


@dataclass
class PostgresData:
    rows: dict[str, list[Row]]

    def counts(self) -> dict[str, int]:
        return {name: len(self.rows[name]) for name in COUNTED_TABLES}


def read_postgres(package: Path, catalog: CatalogData) -> PostgresData:
    """Réutiliser la sélection du catalogue, en distinguant clé absente et clé non retenue."""
    sources = {name: csv_rows(package, name) for name in TABLES}
    offers = csv_rows(package, "offers")
    pairs = {(r["product_id"], r["seller_id"]): r["offer_id"] for r in offers}
    triples = {(r["product_id"], r["seller_id"], r["hub_id"]): r["offer_id"] for r in offers}
    if len(pairs) != len(offers) or len(triples) != len(offers):
        raise DatasetError("Offres ambiguës pour les clés produit/vendeur/hub")
    customers = {r["order_id"]: r["customer_id"] for r in sources["orders"]}
    sku_by_item: dict[str, str] = {}
    all_items = {r["order_item_id"] for r in sources["order_items"]}
    chosen_orders = set(catalog.order_ids)
    chosen_offers = {r["_id"] for r in catalog.documents["offers"]}
    chosen_items = {r["order_item_id"] for r in sources["order_items"] if r["order_id"] in chosen_orders}
    rows: dict[str, list[Row]] = {name: [] for name in TABLES}
    try:
        for r in sources["orders"]:
            if r["order_id"] in chosen_orders:
                rows["orders"].append({
                    "id": r["order_id"], "ordered_at": utc_timestamp(r["ordered_at"]), "customer_id": r["customer_id"],
                    "status": "CONFIRMED", "historical_status": r["simulated_status"], "currency": "GBP",
                    "total_gbp": r["merchandise_total_gbp"], "provenance_kind": r["provenance_kind"]})
        for r in sources["order_items"]:
            if r["order_id"] not in customers:
                raise DatasetError(f"Commande absente du paquet : {r['order_id']}")
            sku = pairs[(r["product_id"], r["seller_id"])]
            if r["order_id"] in chosen_orders:
                sku_by_item[r["order_item_id"]] = sku
                rows["order_items"].append({
                    "id": r["order_item_id"], "order_id": r["order_id"], "sku": sku, "quantity": r["quantity"],
                    "unit_price_gbp": r["unit_price_gbp"], "product_id": r["product_id"],
                    "seller_id": r["seller_id"], "provenance_kind": r["provenance_kind"]})
        for r in sources["payments"]:
            if r["order_id"] not in customers:
                raise DatasetError(f"Commande absente du paquet : {r['order_id']}")
            if r["order_id"] in chosen_orders:
                rows["payments"].append({
                    "payment_id": r["payment_id"], "order_id": r["order_id"], "shipment_id": r["shipment_id"] or None,
                    "payment_type": r["payment_type"], "method": r["method"], "amount_gbp": r["amount_gbp"],
                    "currency": "GBP", "status": r["status"], "created_at": utc_timestamp(r["payment_at"]),
                    "provenance_kind": r["provenance_kind"]})
        for name in ("inventory", "stock_reservations", "inventory_movements"):
            for r in sources[name]:
                sku = triples[(r["product_id"], r["seller_id"], r["hub_id"])]
                item = r.get("order_item_id") or None
                if item is not None and item not in all_items:
                    raise DatasetError(f"Ligne absente du paquet : {item}")
                if sku not in chosen_offers:
                    continue
                common: Row = {key: r[key] for key in ("product_id", "seller_id", "hub_id", "provenance_kind")}
                common["sku"] = sku
                if name == "inventory":
                    common.update(available=r["available_quantity"], reserved=r["reserved_quantity"],
                                  on_hand=r["on_hand_quantity"], updated_at=utc_timestamp(r["snapshot_at"]))
                elif name == "stock_reservations":
                    common.update(reservation_id=r["reservation_id"], order_id=None, quantity=r["quantity"],
                                  status=r["status"], created_at=utc_timestamp(r["created_at"]))
                else:
                    common.update(movement_id=r["movement_id"], order_item_id=item if item in chosen_items else None,
                                  movement_type=r["movement_type"], quantity_delta=r["quantity_delta"],
                                  occurred_at=utc_timestamp(r["occurred_at"]))
                rows[name].append(common)
    except (KeyError, ValueError) as exc:
        raise DatasetError(f"Clé absente ou valeur invalide dans le paquet PostgreSQL : {exc}") from exc
    stock = {r["sku"] for r in rows["inventory"]}
    rows.update(read_delivery(package, customers, chosen_orders, sku_by_item))
    for name, (_, columns) in COUNTED_TABLES.items():
        records = rows[name]
        if name != "shipment_items":
            ids = [r[columns[0]] for r in records]
            if len(ids) != len(set(ids)):
                raise DatasetError(f"Identifiants dupliqués : {name}")
        if any(not r["provenance_kind"] for r in records):
            raise DatasetError(f"provenance_kind absent : {name}")
        if name in {"order_items", "stock_reservations", "inventory_movements"}:
            if any(r["sku"] not in stock for r in records):
                raise DatasetError(f"Stock absent pour une référence : {name}")
    if {r["id"] for r in rows["orders"]} != chosen_orders or stock != chosen_offers:
        raise DatasetError("Commandes ou stock absents pour la sélection du catalogue")
    return PostgresData(rows)


def run_binary_command(args: list[str], *, input: bytes) -> subprocess.CompletedProcess[bytes]:
    # Aucun mode texte : conserver les LF même sous Windows, notamment pour les commandes \copy.
    return subprocess.run(args, input=input, capture_output=True, check=False, timeout=600)  # noqa: S603


def _copy(script: io.StringIO, table: str, columns: tuple[str, ...], rows: Iterable[Iterable[str | None]]) -> None:
    script.write(f"\\copy {table} ({', '.join(columns)}) FROM STDIN WITH (FORMAT csv)\n")
    csv.writer(script, lineterminator="\n").writerows(rows)
    script.write("\\.\n")


def _stage_parent(script: io.StringIO, name: str, data: PostgresData) -> None:
    table, columns = COUNTED_TABLES[name]
    key, references = PARENTS[name]
    stage = f"demo_{name}"
    column_list = ", ".join(columns)
    script.write(f"CREATE TEMP TABLE {stage} ON COMMIT DROP AS\n"
                 f"SELECT {column_list} FROM {table} WITH NO DATA;\n")  # noqa: S608 -- Constantes.
    _copy(script, stage, columns, ([row[column] for column in columns] for row in data.rows[name]))
    match = _match_key(key)
    guards = "".join(f"\n    AND NOT EXISTS (SELECT 1 FROM {child} AS ref WHERE {condition})"  # noqa: S608
                     for child, condition in references)
    script.write(f"DELETE FROM {table} AS target WHERE target.provenance_kind IS NOT NULL\n"  # noqa: S608
                 f"    AND NOT EXISTS (SELECT 1 FROM {stage} AS source WHERE {match}){guards};\n")


def _match_key(key: Sequence[str]) -> str:
    return " AND ".join(f"source.{column} = target.{column}" for column in key)


def _upsert_parent(script: io.StringIO, name: str) -> None:
    table, columns = COUNTED_TABLES[name]
    key, _ = PARENTS[name]
    column_list = ", ".join(columns)
    updates = ", ".join(f"{column} = EXCLUDED.{column}" for column in columns
                        if column not in key and column != "provenance_kind")
    script.write(f"INSERT INTO {table} AS target ({column_list})\n"  # noqa: S608 -- Constantes.
                 f"SELECT {column_list} FROM demo_{name}\n"
                 f"ON CONFLICT ({', '.join(key)}) DO UPDATE SET {updates}\n"
                 "WHERE target.provenance_kind IS NOT NULL;\n")


def _count_rows(name: str, table: str) -> str:
    # Un ancien parent encore utilisé reste marqué comme issu du jeu, hors des volumes du paquet courant.
    source = ""
    if name in PARENTS or name == "hubs":
        key = ("hub_id",) if name == "hubs" else PARENTS[name][0]
        source = f" JOIN demo_{name} AS source ON {_match_key(key)}"
    return (f"'{name}', (SELECT count(*) FROM {table} AS target{source} "  # noqa: S608 -- Constantes.
            "WHERE target.provenance_kind IS NOT NULL)")


def _replace_hubs(script: io.StringIO, data: PostgresData) -> None:
    script.write("""CREATE TEMP TABLE demo_hubs ON COMMIT DROP AS
SELECT hub_id, name, kind, assignable, provenance_kind FROM delivery.hubs WITH NO DATA;
CREATE TEMP TABLE demo_hub_snapshot ON COMMIT DROP AS
SELECT hub_id, capacity, occupied FROM delivery.hub_occupancy WITH NO DATA;
""")
    _copy(script, "demo_hubs", HUB_COLUMNS, ([row[col] for col in HUB_COLUMNS] for row in data.rows["hubs"]))
    _copy(script, "demo_hub_snapshot", OCCUPANCY_COLUMNS,
          ([row[col] for col in OCCUPANCY_COLUMNS] for row in data.rows["hub_occupancy"]))
    script.write("""INSERT INTO delivery.hubs AS hub (hub_id, name, kind, assignable, provenance_kind)
SELECT hub_id, name, kind, assignable, provenance_kind FROM demo_hubs
ON CONFLICT (hub_id) DO UPDATE SET name = EXCLUDED.name, kind = EXCLUDED.kind,
    assignable = EXCLUDED.assignable, provenance_kind = EXCLUDED.provenance_kind
WHERE hub.provenance_kind IS NOT NULL;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM demo_hubs JOIN delivery.hubs USING (hub_id)
               WHERE delivery.hubs.provenance_kind IS NULL) THEN
        RAISE EXCEPTION 'Un hub du paquet porte le même identifiant qu’un hub hors du jeu';
    END IF;
    PERFORM 1 FROM delivery.hub_occupancy JOIN demo_hub_snapshot USING (hub_id)
    ORDER BY hub_id FOR UPDATE OF hub_occupancy;
END $$;
INSERT INTO delivery.hub_occupancy (hub_id, capacity, occupied)
SELECT snapshot.hub_id, snapshot.capacity, snapshot.occupied +
    (SELECT count(*) FROM delivery.hub_manual_places WHERE hub_id = snapshot.hub_id)
FROM demo_hub_snapshot AS snapshot
ON CONFLICT (hub_id) DO UPDATE SET capacity = EXCLUDED.capacity, occupied = EXCLUDED.occupied,
    updated_at = now();
""")


def import_postgres(data: PostgresData, cache: Path, *, run: BinaryRunner = run_binary_command) -> dict[str, int]:
    """Une session et une transaction pour remplacer le jeu et relire ses volumes."""
    script = io.StringIO(newline="")
    script.write("SET TIME ZONE 'UTC';\nBEGIN;\n")
    for table in REQUIRED_TABLES:
        # Noms de tables constants ; aucune valeur du paquet n'entre dans le SQL.
        script.write(f"DO $$ BEGIN IF to_regclass('{table}') IS NULL THEN "  # noqa: S608
                     "RAISE EXCEPTION 'Tables absentes : lancer make up'; END IF; END $$;\n")
    script.write("""CREATE TEMP TABLE demo_processed_events ON COMMIT DROP AS
SELECT event_id, shipment_id, outcome FROM delivery.processed_events WITH NO DATA;
""")
    _copy(script, "demo_processed_events", ("event_id", "shipment_id", "outcome"),
          ((row["event_id"], row["shipment_id"], "APPLIED") for row in data.rows["shipment_events"]))
    script.write("""-- Le service inventaire prend le verrou partagé pour les transitions de réservation.
DO $$ BEGIN PERFORM pg_advisory_xact_lock(hashtextextended('inventory:seed', 0)); END $$;
DELETE FROM delivery.processed_events AS p USING (
    SELECT event_id FROM delivery.shipment_events WHERE provenance_kind IS NOT NULL
    UNION
    SELECT event_id FROM demo_processed_events
) AS demo WHERE p.event_id = demo.event_id AND p.response_code IS NULL
  AND NOT EXISTS (SELECT 1 FROM delivery.shipment_events AS api
                  WHERE api.event_id = p.event_id AND api.provenance_kind IS NULL);
""")
    for name, (table, _) in (DELIVERY_TABLES | TABLES).items():
        if name not in PARENTS:
            script.write(f"DELETE FROM {table} WHERE provenance_kind IS NOT NULL;\n")  # noqa: S608 -- Constantes.
    for name in PARENTS:
        _stage_parent(script, name, data)
    script.write("""-- Rejouer l'effet des réservations API sur le relevé, sans modifier leurs lignes.
UPDATE demo_inventory AS snapshot
SET available = greatest(0, snapshot.available - api.unavailable),
    reserved = snapshot.reserved + api.pending
FROM (
    SELECT sku, sum(quantity) AS unavailable,
           coalesce(sum(quantity) FILTER (WHERE status = 'RESERVED'), 0) AS pending
    FROM inventory.stock_reservations
    WHERE provenance_kind IS NULL AND status IN ('RESERVED', 'CONFIRMED')
    GROUP BY sku
) AS api
WHERE api.sku = snapshot.sku;
""")
    for name, (table, columns) in reversed(TABLES.items()):
        if name in PARENTS:
            _upsert_parent(script, name)
        else:
            _copy(script, table, columns, ([row[column] for column in columns] for row in data.rows[name]))
    _replace_hubs(script, data)
    for name, (table, columns) in reversed(DELIVERY_TABLES.items()):
        if name in PARENTS:
            _upsert_parent(script, name)
        else:
            _copy(script, table, columns, ([row[column] for column in columns] for row in data.rows[name]))
    script.write("""INSERT INTO delivery.processed_events (event_id, shipment_id, outcome)
SELECT event_id, shipment_id, outcome FROM demo_processed_events ON CONFLICT (event_id) DO NOTHING;
""")
    counts = ", ".join(_count_rows(name, table) for name, (table, _) in COUNTED_TABLES.items())
    expected = data.counts()
    expected_json = json.dumps(expected)
    script.write(f"""CREATE TEMP VIEW demo_counts AS SELECT jsonb_build_object({counts}) AS counts;
DO $$ DECLARE actual jsonb; BEGIN
    SELECT counts INTO actual FROM demo_counts;
    IF actual <> '{expected_json}'::jsonb THEN
        RAISE EXCEPTION 'Comptes PostgreSQL après import %, attendus %', actual, '{expected_json}';
    END IF;
END $$;
SELECT counts FROM demo_counts;
COMMIT;
""")  # noqa: S608 -- Noms de tables constants et comptes entiers.
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / "postgres.sql"
    content = script.getvalue().encode("utf-8")
    path.write_bytes(content)
    result = run(["docker", "compose", "exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "market",
                  "-X", "-qAt", "-v", "ON_ERROR_STOP=1"], input=content)
    if result.returncode:
        raise DatasetError("Import PostgreSQL échoué : " + result.stderr.decode("utf-8", errors="replace")[-3000:])
    try:
        actual: object = json.loads(result.stdout.decode("utf-8").strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        raise DatasetError("Comptes PostgreSQL après import illisibles") from exc
    if actual != expected:
        raise DatasetError(f"Comptes PostgreSQL après import {actual}, attendus {expected}")
    return expected
