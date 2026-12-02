from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import pytest
from delta.tables import DeltaTable
from market_batch.raw.demo import ingest_archive
from pyspark.sql import SparkSession
from pyspark.sql import functions as F


def test_demo_archive_keeps_original_fields_and_replaces_file_rows(spark: SparkSession, tmp_path: Path) -> None:
    archive = tmp_path / "demo.zip"
    raw = tmp_path / "raw"
    source = "tables/delivery_events.csv"
    manifest = '{"provenance_kind":"synthetic"}\r\n'

    with ZipFile(archive, "w") as package:
        package.writestr(source, 'event_id,event_type,note\r\n0001,RETURN_PROCESSED,"a\r\nb"\r\n')
        package.writestr("provenance.json", manifest)

    ingest_archive(spark, archive, sha256(archive.read_bytes()).hexdigest(), str(raw))
    destination = str(raw / "demo_delivery_events")
    first = spark.read.format("delta").load(destination)
    assert [row.asDict() for row in first.collect()] == [
        {
            "event_id": "0001",
            "event_type": "RETURN_PROCESSED",
            "note": "a\r\nb",
            "_source_file": source,
            "_line_no": 1,
        }
    ]
    provenance = spark.read.format("delta").load(str(raw / "demo_provenance")).first()
    assert provenance is not None and provenance.content == manifest

    other_source = "delivery_events.csv"
    other_rows = first.withColumn("_source_file", F.lit(other_source))
    other_rows.write.format("delta").mode("append").save(destination)
    with ZipFile(archive, "w") as package:
        package.writestr(source, "event_id,event_type,note\r\n0002,DELIVERED,\r\n")
    digest = sha256(archive.read_bytes()).hexdigest()
    for _ in range(2):
        ingest_archive(spark, archive, digest, str(raw))
        if _ == 0:
            versions = DeltaTable.forPath(spark, destination).history().count()
    # Le second lancement du même paquet n'écrit plus rien.
    assert DeltaTable.forPath(spark, destination).history().count() == versions
    rows = spark.read.format("delta").load(destination).orderBy("event_id").collect()
    assert [(row.event_id, row.note, row._source_file, row._line_no) for row in rows] == [
        ("0001", "a\r\nb", other_source, 1),
        ("0002", "", source, 1),
    ]


def test_demo_archive_rejects_a_wrong_checksum_before_writing(spark: SparkSession, tmp_path: Path) -> None:
    archive = tmp_path / "demo.zip"
    raw = tmp_path / "raw"
    with ZipFile(archive, "w") as package:
        package.writestr("orders.csv", "order_id\n0001\n")

    with pytest.raises(ValueError, match="SHA-256"):
        ingest_archive(spark, archive, "0" * 64, str(raw))
    assert not raw.exists()
