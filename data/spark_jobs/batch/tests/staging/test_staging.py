import json
import logging
from pathlib import Path

import pytest
from market_batch.common.settings import Settings
from market_batch.staging import run, stage
from pyspark.sql import SparkSession

_PERSONAL_FIELDS = {
    "customer_id",
    "email",
    "display_name",
    "address",
    "shipping_address_id",
    "phone",
    "first_name",
    "last_name",
    "full_name",
}


def test_staging_requires_key_before_starting_spark() -> None:
    for key in ("", "court", "change-me-local" + "x" * 30):
        with pytest.raises(ValueError, match="PSEUDONYMIZATION_KEY"):
            run(Settings(pseudonymization_key=key))


def test_staging_and_quarantine_contain_no_personal_columns(
    spark: SparkSession, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    raw_root = (tmp_path / "raw").as_uri()
    staging_root = (tmp_path / "staging").as_uri()
    personal = {
        "customer_id": "identifiant-source-client",
        "email": "fixture@example.invalid",
        "display_name": "Nom de test",
        "address": "Adresse de test",
    }
    envelope = {
        "event_id": "787c8b79-0702-4dd0-baa0-e89926036f36",
        "event_type": "OrderConfirmed",
        "occurred_at": "2026-11-27T10:00:00Z",
        "schema_version": 1,
    }
    order = {"order_id": "platform-1", "total_gbp": "12.34", "lines": [{"sku": "offer-A", "quantity": 2}]}
    messages = [
        json.dumps({**envelope, "payload": {**order, **personal}}),
        json.dumps({**envelope, "payload": {**order, **personal, "lines": [{"sku": "offer-A"}]}}),
        '{"email":"fixture@example.invalid",',
        json.dumps({**envelope, "payload": {**personal, "total_gbp": "12.34", "lines": order["lines"]}}),
        # Jackson peut accepter un premier objet suivi d'une deuxième valeur.
        json.dumps({**envelope, "payload": {**order, **personal}}) + " {}",
        json.dumps({**envelope, "payload": {**order, **personal, "order_id": personal}}),
        json.dumps({**envelope, "payload": {**order, **personal}}) + "] {}",
        # Annulation de saga : événement valide d'un autre type, ni rejeté ni mis en staging.
        json.dumps({**envelope, "event_type": "OrderCancelled", "payload": {"order_id": "platform-1"}}),
    ]
    spark.createDataFrame(
        [("orders.events", 0, offset, value) for offset, value in enumerate(messages)],
        "topic string, partition int, offset long, value string",
    ).write.format("delta").save(f"{raw_root}/orders_events")
    spark.createDataFrame(
        [
            ("demo-1", personal["customer_id"], "25.99", "2026-11-26T13:00:00Z", "real", "ADR-address", 1),
            ("demo-2", personal["customer_id"], "invalid", "2026-11-26T13:00:00Z", "synthetic", "ADR-other", 2),
        ],
        "order_id string, customer_id string, merchandise_total_gbp string, ordered_at string, "
        "provenance_kind string, shipping_address_id string, _line_no long",
    ).selectExpr("*", "'tables/orders.csv' AS _source_file").write.format("delta").save(f"{raw_root}/demo_orders")

    settings = Settings(pseudonymization_key=chr(0x41) * 80)
    with caplog.at_level(logging.WARNING):
        stage(spark, settings, raw_root=raw_root, staging_root=staging_root)
        stage(spark, settings, raw_root=raw_root, staging_root=staging_root)

    orders = spark.read.format("delta").load(f"{staging_root}/orders")
    quarantine = spark.read.format("delta").load(f"{staging_root}/_quarantine/orders")
    assert _PERSONAL_FIELDS.isdisjoint(orders.columns)
    assert _PERSONAL_FIELDS.isdisjoint(quarantine.columns)
    rows = {row.order_id: row.asDict() for row in orders.collect()}
    assert orders.count() == len(rows) == 2
    assert rows["platform-1"]["source"] == rows["platform-1"]["provenance_kind"] == "platform"
    assert rows["demo-1"]["source"] == "demo"
    assert rows["demo-1"]["provenance_kind"] == "real"
    assert rows["platform-1"]["customer_pseudo_id"] == rows["demo-1"]["customer_pseudo_id"]
    assert str(rows["demo-1"]["total_gbp"]) == "25.99"
    assert "shipments_events" in caplog.text

    rejected = quarantine.collect()
    assert len(rejected) == 7
    assert {row.offset for row in rejected if row.topic == "orders.events"} == {1, 2, 3, 4, 5, 6}
    assert [(row._source_file, row._line_no) for row in rejected if row.topic is None] == [
        ("tables/orders.csv", 2),
    ]
    for row in rejected:
        assert _PERSONAL_FIELDS.isdisjoint(json.loads(row.payload))
        assert all(value not in row.payload for value in [*personal.values(), "ADR-other"])
        assert row.rule and row.quarantined_at

    items = spark.read.format("delta").load(f"{staging_root}/order_items")
    assert [tuple(row) for row in items.select("order_id", "line_no", "sku", "quantity").collect()] == [
        ("platform-1", 1, "offer-A", 2),
    ]


def test_shipment_mapping_deduplicates_kafka_and_preserves_demo_provenance(spark: SparkSession, tmp_path: Path) -> None:
    raw_root = (tmp_path / "raw").as_uri()
    staging_root = (tmp_path / "staging").as_uri()
    event_id = "e7599274-5d9c-4c5b-a5b2-ed1dd80ed01a"
    envelope = {
        "event_id": event_id,
        "event_type": "ShipmentStatusChanged",
        "occurred_at": "2026-11-27T10:00:00Z",
        "schema_version": 1,
    }
    messages = [
        json.dumps({**envelope, "payload": {"shipment_id": "shipment-1", "status": "IN_TRANSIT"}}),
        json.dumps(
            {
                **envelope,
                "payload": {"shipment_id": "shipment-1", "status": "AT_HUB", "hub_id": "hub-1", "occupancy_delta": 1},
            }
        ),
        json.dumps({**envelope, "payload": {"shipment_id": "shipment-1"}}),
    ]
    spark.createDataFrame(
        [("shipments.events", 0, offset, value) for offset, value in enumerate(messages)],
        "topic string, partition int, offset long, value string",
    ).write.format("delta").save(f"{raw_root}/shipments_events")
    spark.createDataFrame(
        [("demo-event", "demo-shipment", "RETURN_PROCESSED", "2026-11-26T13:00:00Z", "hub-1", "", "synthetic")],
        "event_id string, shipment_id string, event_type string, event_at string, hub_id string, "
        "occupancy_delta string, provenance_kind string",
    ).selectExpr("*", "'tables/delivery_events.csv' AS _source_file", "CAST(1 AS BIGINT) AS _line_no").write.format(
        "delta"
    ).save(f"{raw_root}/demo_delivery_events")

    stage(spark, Settings(pseudonymization_key=chr(0x43) * 40), raw_root=raw_root, staging_root=staging_root)
    output = spark.read.format("delta").load(f"{staging_root}/shipment_events")
    actual = (
        output.selectExpr(
            "event_id",
            "status",
            "hub_id",
            "occupancy_delta",
            "source",
            "provenance_kind",
            "CAST(occurred_at AS STRING)",
        )
        .orderBy("source")
        .collect()
    )
    assert [tuple(row) for row in actual] == [
        ("demo-event", "RETURN_PROCESSED", "hub-1", None, "demo", "synthetic", "2026-11-26 13:00:00"),
        (event_id, "AT_HUB", "hub-1", 1, "platform", "platform", "2026-11-27 10:00:00"),
    ]
    rejected = spark.read.format("delta").load(f"{staging_root}/_quarantine/shipment_events")
    assert [tuple(row) for row in rejected.select("offset", "rule").collect()] == [(2, "shipment_status_valid")]
