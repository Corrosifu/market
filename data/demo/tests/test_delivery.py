from uuid import NAMESPACE_URL, uuid5

import pytest

from data.demo.dataset import read_catalog
from data.demo.delivery import read_delivery
from data.demo.errors import DatasetError
from data.demo.postgres import read_postgres


def test_delivery_mapping_keeps_selected_orders_provenance_and_replay_ids(packet):
    data = read_postgres(packet, read_catalog(packet, "ci", ci_orders=2))
    a, b = data.rows["shipments"]
    assert (a["id"], a["order_id"], a["customer_id"], a["seller_id"], a["status"]) == (
        "shipment-a", "order-a", "customer-a", "SELLER_SYN_extra", "DELIVERED")
    assert (b["id"], b["status"]) == ("shipment-b", "RETURNED")
    assert (a["created_at"], a["updated_at"]) == ("2026-05-01T13:00:00+00:00", "2026-05-03T10:00:00+00:00")
    assert (a["hub_id"], a["origin_hub_id"], a["carrier_id"], a["tracking_number"], a["provenance_kind"]) == (
        "HUB_SYN_01", "HUB_SYN_01", "carrier", "tracking-a", "synthetic")
    assert data.rows["shipment_items"] == [
        {"shipment_id": f"shipment-{v}", "order_item_id": f"line-{v}", "sku": f"OFFER_SYN_{v}",
         "quantity": "6", "provenance_kind": "derived"} for v in "ab"
    ]
    assert [(row["shipment_id"], row["status"]) for row in data.rows["shipment_events"]] == [
        ("shipment-a", "CREATED"), ("shipment-a", "DELIVERED"), ("shipment-b", "CREATED"),
        ("shipment-b", "RETURNED")]
    for row in data.rows["shipment_events"]:
        assert row["event_id"] == str(uuid5(NAMESPACE_URL, "market:shipment-event:" + row["source_event_id"]))
        assert row["provenance_kind"] == "synthetic"
        assert row["occurred_at"].endswith("+00:00")
        assert (row["hub_id"], row["occupancy_delta"]) == ("HUB_SYN_01", "0")


@pytest.mark.parametrize(("table", "before", "after", "message"), [
    ("delivery_events", ",1,CREATED,", ",2,CREATED,", "rang 1 CREATED"),
    ("shipments", "2026-05-03T10:00:00", "", "terminal_event_at"),
    ("shipments", "order-c", "order-absent", "order-absent"),
    ("shipments", ",DELIVERED,", ",CANCELLED,", "CANCELLED"),
    ("delivery_events", ",DELIVERED,", ",CANCELLED,", "CANCELLED"),
])
def test_delivery_rejects_invalid_source_before_loading(packet, table, before, after, message):
    path = packet / "tables" / f"{table}.csv"
    path.write_text(path.read_text(encoding="utf-8").replace(before, after), encoding="utf-8")
    with pytest.raises(DatasetError, match=message):
        read_postgres(packet, read_catalog(packet, "ci", ci_orders=2))


def test_delivery_loads_all_packet_hubs_and_snapshot_in_both_profiles(packet):
    for profile in ("ci", "demo"):
        data = read_postgres(packet, read_catalog(packet, profile, ci_orders=1))
        assert data.rows["hubs"] == [{
            "hub_id": "HUB_SYN_01", "name": "HUB_SYN_01", "kind": "LOCAL", "assignable": "false",
            "provenance_kind": "synthetic_configuration",
        }]
        assert data.rows["hub_occupancy"] == [{"hub_id": "HUB_SYN_01", "capacity": "300", "occupied": "0"}]


def test_delivery_item_has_null_sku_when_order_line_offer_is_missing(packet):
    delivery = read_delivery(
        packet, {f"order-{v}": f"customer-{v}" for v in "abc"}, {"order-a", "order-b"},
        {"line-b": "OFFER_SYN_b"},
    )
    assert {row["order_item_id"]: row["sku"] for row in delivery["shipment_items"]} == {
        "line-a": None, "line-b": "OFFER_SYN_b",
    }


def test_delivery_rejects_hub_missing_from_snapshot(packet):
    (packet / "tables" / "hub_snapshot.csv").write_text("hub_id,occupancy\n", encoding="utf-8")
    with pytest.raises(DatasetError, match=r"HUB_SYN_01 absent de hub_snapshot\.csv"):
        read_postgres(packet, read_catalog(packet, "ci", ci_orders=2))


@pytest.mark.parametrize("character", ["\0", "\r", "\n"], ids=["nul", "cr", "lf"])
def test_delivery_rejects_control_characters_in_source_values(packet, character):
    path = packet / "tables" / "hubs.csv"
    with path.open("a", encoding="utf-8", newline="") as stream:
        stream.write(f'HUB_SYN_02,"Nom{character}interdit",300,synthetic_configuration\n')
    with (packet / "tables" / "hub_snapshot.csv").open("a", encoding="utf-8") as stream:
        stream.write("HUB_SYN_02,0\n")
    with pytest.raises(DatasetError, match=r"Caractère interdit dans hubs\.csv, colonne name"):
        read_postgres(packet, read_catalog(packet, "ci", ci_orders=2))
