"""Correspondance des tables de livraison du paquet v3 vers PostgreSQL."""
import re
from collections.abc import Iterator, Mapping, Set
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from data.demo.dataset import iter_csv_rows, utc_timestamp
from data.demo.errors import DatasetError

Row = dict[str, str | None]
STATUSES = {
    "CREATED", "PICKING", "PACKED", "HANDED_TO_CARRIER", "IN_TRANSIT", "AT_HUB",
    "OUT_FOR_DELIVERY", "DELIVERED", "FAILED_ATTEMPT", "RETURNED",
}
FORBIDDEN_TEXT = re.compile(r"[\x00\r\n]")


def _validate_text(values: Mapping[str, str], source: str) -> None:
    for column, value in values.items():
        if isinstance(value, str) and FORBIDDEN_TEXT.search(value):
            raise DatasetError(f"Caractère interdit dans {source}, colonne {column} (NUL, CR ou LF)")


def _delivery_rows(package: Path, table: str) -> Iterator[dict[str, str]]:
    source = f"{table}.csv"
    for row in iter_csv_rows(package, table):
        _validate_text(row, source)
        yield row


def _status(value: str) -> str:
    if value not in STATUSES:
        raise DatasetError(f"Statut de livraison inconnu : {value}")
    return value


def _hubs(package: Path) -> tuple[list[Row], list[Row]]:
    snapshot = {row["hub_id"]: row["occupancy"] for row in _delivery_rows(package, "hub_snapshot")}
    hubs: list[Row] = []
    occupancy: list[Row] = []
    for row in _delivery_rows(package, "hubs"):
        hub = row["hub_id"]
        if not hub.startswith("HUB_SYN_"):
            raise DatasetError(f"Identifiant hors du préfixe des hubs de démonstration : {hub}")
        if hub not in snapshot:
            raise DatasetError(f"Hub {hub} absent de hub_snapshot.csv")
        hubs.append({"hub_id": hub, "name": row["name"] or hub, "kind": "LOCAL", "assignable": "false",
                     "provenance_kind": row["provenance_kind"]})
        occupancy.append({"hub_id": hub, "capacity": row["capacity"], "occupied": snapshot[hub]})
    return hubs, occupancy


def _events(
    package: Path, shipments: Set[str], selected: Set[str],
) -> tuple[dict[str, str], list[Row]]:
    created: dict[str, str] = {}
    events: list[Row] = []
    for row in _delivery_rows(package, "delivery_events"):
        shipment = row["shipment_id"]
        if shipment not in shipments:
            raise DatasetError(f"Colis absent du paquet : {shipment}")
        status = row["event_type"]
        if status == "RETURN_PROCESSED":
            continue
        _status(status)
        if row["event_sequence"] == "1" and status == "CREATED":
            created[shipment] = utc_timestamp(row["event_at"])
        if shipment in selected:
            source = row["event_id"]
            events.append({
                "event_id": str(uuid5(NAMESPACE_URL, "market:shipment-event:" + source)),
                "shipment_id": shipment, "status": status, "occurred_at": utc_timestamp(row["event_at"]),
                "hub_id": row["hub_id"] or None, "occupancy_delta": row["occupancy_delta"] or None,
                "source_event_id": source, "provenance_kind": row["provenance_kind"],
            })
    return created, events


def read_delivery(
    package: Path, customers: Mapping[str, str], orders: Set[str], sku_by_item: Mapping[str, str],
) -> dict[str, list[Row]]:
    """Valider les colis du paquet et charger ceux des commandes retenues."""
    try:
        hubs, occupancy = _hubs(package)
        shipments = {row["shipment_id"]: row for row in _delivery_rows(package, "shipments")}
        selected = {identity for identity, row in shipments.items() if row["order_id"] in orders}
        created, events = _events(package, shipments.keys(), selected)
        records: list[Row] = []
        for identity, row in shipments.items():
            order = row["order_id"]
            if order not in customers:
                raise DatasetError(f"Commande absente du paquet : {order}")
            if identity not in created:
                raise DatasetError(f"Événement de rang 1 CREATED absent : {identity}")
            if not row["terminal_event_at"]:
                raise DatasetError(f"terminal_event_at absent : {identity}")
            status = _status(row["status"])
            if identity in selected:
                customer = customers[order]
                _validate_text({"customer_id": customer}, "orders.csv")
                records.append({
                    "id": identity, "order_id": order, "customer_id": customer, "status": status,
                    "seller_id": row["seller_id"], "hub_id": row["destination_hub_id"],
                    "origin_hub_id": row["origin_hub_id"], "carrier_id": row["carrier_id"],
                    "tracking_number": row["tracking_number"], "created_at": created[identity],
                    "updated_at": utc_timestamp(row["terminal_event_at"]), "provenance_kind": row["provenance_kind"],
                })
        items: list[Row] = []
        for row in _delivery_rows(package, "shipment_items"):
            shipment = row["shipment_id"]
            if shipment not in shipments:
                raise DatasetError(f"Colis absent du paquet : {shipment}")
            if shipment in selected:
                item = row["order_item_id"]
                sku = sku_by_item.get(item)
                if sku is not None:
                    _validate_text({"offer_id": sku}, "offers.csv")
                items.append({"shipment_id": shipment, "order_item_id": item, "sku": sku,
                              "quantity": row["quantity"], "provenance_kind": row["provenance_kind"]})
    except (KeyError, ValueError) as exc:
        raise DatasetError(f"Clé absente ou valeur invalide dans les tables de livraison : {exc}") from exc
    return {"hubs": hubs, "hub_occupancy": occupancy, "shipments": records,
            "shipment_items": items, "shipment_events": events}
