"""Représentation Delta des fichiers du paquet de démonstration vérifié."""

import csv
import hashlib
import io
import json
import logging
import re
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import TextIO
from zipfile import ZipFile, ZipInfo

from delta.tables import DeltaTable
from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import LongType, StringType, StructType

_LOGGER = logging.getLogger(__name__)
ARCHIVE_NAME = "Market_English_v3.zip"
# Empreinte de data/demo/manifest.json, hors du périmètre de copie de l'image batch.
ARCHIVE_SHA256 = "2d49c280ead8d97d73b9fe81501f86b7c5b65d316513476a3712b01854d1a2a7"


def _table_members(package: ZipFile) -> dict[str, ZipInfo]:
    members = {}
    for member in package.infolist():
        if member.is_dir():
            continue
        path = PurePosixPath(member.filename)
        if path.is_absolute() or ".." in path.parts or not re.fullmatch(r"[A-Za-z0-9_./-]+", member.filename):
            raise ValueError(f"Chemin inattendu dans le ZIP de démonstration : {member.filename}")
        name = f"demo_{path.stem}"
        if name in members:
            raise ValueError(f"Nom de table de démonstration en double : {name}")
        members[name] = member
    return members


def _write_records(source: TextIO, member: ZipInfo, records_path: Path) -> list[str]:
    suffix = PurePosixPath(member.filename).suffix
    columns = ["content"]
    rows: Iterator[list[str]]
    if suffix == ".csv":
        rows = csv.reader(source, strict=True)
        columns = next(rows, [])
        if (
            not columns
            or any(not column or column.lower() in {"_source_file", "_line_no"} for column in columns)
            or len({column.lower() for column in columns}) != len(columns)
        ):
            raise ValueError(f"En-tête CSV invalide : {member.filename}")
    elif suffix == ".jsonl":
        rows = ([line] for line in source)
    else:
        rows = iter([[source.read()]])

    # Convertir en flux JSON pour conserver même les champs CSV vides et multilignes,
    # sans collecter tout le fichier dans la mémoire du driver.
    with records_path.open("w", encoding="utf-8", newline="\n") as records:
        for line_number, row in enumerate(rows, start=1):
            if len(row) != len(columns):
                raise ValueError(f"Nombre de champs CSV invalide : {member.filename}, ligne {line_number}")
            values = dict(zip(columns, row, strict=True))
            records.write(
                json.dumps(
                    {**values, "_source_file": member.filename, "_line_no": line_number},
                    ensure_ascii=False,
                )
                + "\n"
            )
    return columns


def ingest_archive(spark: SparkSession, archive: Path, expected_sha256: str, raw_root: str) -> None:
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected_sha256:
            raise ValueError(f"SHA-256 du cache de démonstration incorrect : {archive.name}")
        stream.seek(0)
        # Un paquet déjà déposé en entier n'est pas réécrit : la réécriture des 64 tables
        # est coûteuse à chaque lancement du pipeline.
        marker = f"{raw_root.rstrip('/')}/_demo_ingested"
        if DeltaTable.isDeltaTable(spark, marker) and (
            spark.read.format("delta").load(marker).filter(F.col("archive_sha256") == expected_sha256).limit(1).count()
        ):
            _LOGGER.info("Paquet de démonstration déjà déposé en raw, rien à faire (%s).", archive.name)
            return
        with ZipFile(stream) as package, TemporaryDirectory(prefix="market-batch-raw-") as work:
            records_path = Path(work) / "records.jsonl"
            for table, member in _table_members(package).items():
                encoding = "utf-8-sig" if member.filename.endswith(".csv") else "utf-8"
                with package.open(member) as source, io.TextIOWrapper(source, encoding=encoding, newline="") as text:
                    columns = _write_records(text, member, records_path)
                schema = StructType()
                for column in columns:
                    schema.add(column, StringType())
                schema.add("_source_file", StringType()).add("_line_no", LongType())
                (
                    spark.read.schema(schema)
                    .option("mode", "FAILFAST")
                    .json(records_path.as_uri())
                    .write.format("delta")
                    .mode("overwrite")
                    .option("replaceWhere", f"_source_file = '{member.filename}'")
                    .save(f"{raw_root.rstrip('/')}/{table}")
                )
        # Le marqueur est écrit en dernier : un dépôt interrompu est refait au lancement suivant.
        spark.createDataFrame([(expected_sha256,)], "archive_sha256 string").withColumn(
            "ingested_at", F.current_timestamp()
        ).write.format("delta").mode("append").save(marker)
