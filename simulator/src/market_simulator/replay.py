"""Rejeu ordonné par arrivée, tri externe borné en mémoire, bibliothèque standard seule."""
import csv
import heapq
import tempfile
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import TextIO
from uuid import NAMESPACE_URL, uuid5

from market_simulator.events import STATUSES, Event, Source, utc_date
from market_simulator.simulation import Counters

COLUMNS = ("event_id", "shipment_id", "event_sequence", "event_type", "event_at", "hub_id", "occupancy_delta",
           "provenance_kind", "message_id", "received_at", "duplicate_copy", "transport_delay_injected",
           "arrival_sequence")


def _flag(value: str) -> bool:
    if value.lower() not in {"true", "false", "0", "1"}:
        raise ValueError(f"Indicateur booléen invalide : {value!r}")
    return value.lower() in {"true", "1"}


def _source(row: dict[str, str]) -> Source:
    status = row["event_type"]
    if status not in STATUSES:
        raise ValueError(f"Statut hors contrat : {status}")
    if not row["event_id"] or not row["shipment_id"]:
        raise ValueError("Identifiant d'événement ou d'expédition vide")
    delta = int(row["occupancy_delta"]) if row["occupancy_delta"] else None
    if delta is not None and delta not in {-1, 0, 1}:
        raise ValueError("Mouvement physique attendu dans -1, 0 ou 1")
    sequence = int(row["arrival_sequence"])
    if sequence < 1 or int(row["event_sequence"]) < 1:
        raise ValueError("Séquence strictement positive exigée")
    return Source(Event(str(uuid5(NAMESPACE_URL, "market:shipment-event:" + row["event_id"])),
                        row["shipment_id"], status, utc_date(row["event_at"]), row["hub_id"] or None,
                        delta, row["event_id"]),
                  utc_date(row["received_at"]), _flag(row["duplicate_copy"]), row["message_id"] or None,
                  _flag(row["transport_delay_injected"]), sequence)


def _key(row: dict[str, str]) -> tuple[int, int]:
    return int(row["arrival_sequence"]), int(row["_line"])


def _spill(rows: list[dict[str, str]], directory: Path, index: int) -> Path:
    rows.sort(key=_key)
    path = directory / f"part-{index}.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[*COLUMNS, "_line"], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return path


def _rows(stream: TextIO) -> Iterator[dict[str, str]]:
    yield from csv.DictReader(stream)


def replay(path: Path, counters: Counters, *, chunk_size: int = 10000) -> Iterator[Source]:
    if chunk_size < 1:
        raise ValueError("Taille de bloc positive exigée")
    # Valider tout le fichier avant la première publication ; les fichiers restent hors dépôt.
    with tempfile.TemporaryDirectory(prefix="market-replay-") as directory, ExitStack() as stack:
        parts: list[Path] = []
        chunk: list[dict[str, str]] = []
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if (reader.fieldnames is None or len(reader.fieldnames) != len(COLUMNS)
                    or set(reader.fieldnames) != set(COLUMNS)):
                raise ValueError("Colonnes attendues du fichier event_deliveries.csv absentes ou inconnues")
            for line, row in enumerate(reader, 2):
                try:
                    if None in row or any(value is None for value in row.values()):
                        raise ValueError("Nombre de colonnes incorrect")
                    if row["event_type"] == "RETURN_PROCESSED":
                        counters.ignored += 1
                        continue
                    _source(row)
                    chunk.append({name: row[name] for name in COLUMNS} | {"_line": str(line)})
                except (ValueError, KeyError) as error:
                    raise ValueError(f"Ligne {line} : {error}") from error
                if len(chunk) == chunk_size:
                    parts.append(_spill(chunk, Path(directory), len(parts)))
                    chunk = []
            if chunk:
                parts.append(_spill(chunk, Path(directory), len(parts)))
        readers = [_rows(stack.enter_context(part.open(encoding="utf-8", newline=""))) for part in parts]
        for row in heapq.merge(*readers, key=_key):
            yield _source(row)
