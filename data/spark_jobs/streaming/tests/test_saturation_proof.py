"""Preuve déterministe de saturation d'un hub : doublons, seuil lu de la configuration, redémarrage, rejeu.

Un hub de capacité 300 reçoit des événements d'entrée dont les identifiants sont connus d'avance. Le seuil vient de
`Settings.from_environment` (hypothèse 0,90 ou variante 0,85), jamais d'une constante du test.
"""
# ruff: noqa: E501  (messages d'affichage de preuve)
import json
import secrets
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from itertools import chain
from os import environ
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

import psycopg
import pytest
from market_streaming.pipeline import start_query
from market_streaming.settings import Settings
from market_streaming.store import BatchStore
from pyspark.sql import DataFrame, SparkSession

ROOT = Path(__file__).resolve().parents[4]
HUB = "HUB-LOC-1"
CAPACITY = 300
SCHEMA = "event_id string, hub_id string, occurred_at timestamp, occupancy_delta int"
INTERNAL_DUPLICATES = 5  # identifiants répétés dans le même fichier que leur première apparition
REPLAYED_LATER = 10  # identifiants du premier lot rejoués dans le lot suivant


def known_id(index: int) -> UUID:
    return uuid5(NAMESPACE_URL, f"market:saturation-proof:{index}")


def message(index: int) -> str:
    return json.dumps({
        "event_id": str(known_id(index)),
        "event_type": "ShipmentStatusChanged",
        "occurred_at": f"2026-01-01T12:{index % 5:02d}:00Z",
        "payload": {"hub_id": HUB, "occupancy_delta": 1},
    })


def lot(indexes: list[int]) -> list[int]:
    return indexes


def first_lot(unique: int) -> list[int]:
    """`unique - 1` identifiants distincts, dont INTERNAL_DUPLICATES répétés dans le même lot."""
    below = list(range(1, unique))
    return below + below[:INTERNAL_DUPLICATES]


def second_lot(unique: int) -> list[int]:
    """Le dernier identifiant neuf (celui qui atteint le seuil) et des identifiants déjà vus au lot précédent."""
    return [unique, *range(1, REPLAYED_LATER + 1)]


def write(directory: Path, name: str, indexes: list[int]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text("\n".join(message(i) for i in indexes), encoding="utf-8")


def frame(spark: SparkSession, indexes: list[int]) -> DataFrame:
    return spark.createDataFrame(
        [
            (str(known_id(i)), HUB, datetime(2026, 1, 1, 12, i % 5, tzinfo=UTC), 1)
            for i in indexes
        ],
        SCHEMA,
    )


@pytest.fixture(scope="module")
def postgres() -> Iterator[str]:
    """Base jetable : MARKET_STREAMING_TEST_DB_URL si fournie, sinon un PostgreSQL démarré par testcontainers."""
    url = environ.get("MARKET_STREAMING_TEST_DB_URL")
    if url:
        yield url
        return
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("postgres:16.8-alpine", driver=None) as container:
        yield container.get_connection_url()


@pytest.fixture
def database(postgres: str) -> Iterator[str]:
    with psycopg.connect(postgres, autocommit=True) as conn:
        conn.execute("CREATE ROLE realtime_svc")
        conn.execute("CREATE SCHEMA realtime AUTHORIZATION realtime_svc")
        conn.execute("CREATE SCHEMA delivery")
        conn.execute("CREATE TABLE delivery.hub_occupancy (hub_id text PRIMARY KEY, capacity int, occupied int)")
        conn.execute("INSERT INTO delivery.hub_occupancy VALUES (%s, %s, 0)", (HUB, CAPACITY))
        conn.execute("GRANT USAGE ON SCHEMA delivery TO realtime_svc")
        conn.execute("GRANT SELECT (hub_id, capacity) ON delivery.hub_occupancy TO realtime_svc")
        conn.execute((ROOT / "infra/postgres/init/02-realtime.sql").read_text(encoding="utf-8"))
        yield postgres
        conn.execute("DROP SCHEMA realtime CASCADE")
        conn.execute("DROP SCHEMA delivery CASCADE")
        conn.execute("DROP ROLE realtime_svc")


def settings_from_environment(monkeypatch: pytest.MonkeyPatch, threshold: str) -> Settings:
    for name, value in {
        "HUB_SATURATION_THRESHOLD": threshold,
        "HUB_WINDOW_MINUTES": "5",
        "HUB_WATERMARK_MINUTES": "10",
        "HUB_MAX_FUTURE_MINUTES": "60",
        "REALTIME_DB_PASSWORD": secrets.token_hex(8),  # exigé par Settings, jamais utilisé : la base de test est locale
    }.items():
        monkeypatch.setenv(name, value)
    return Settings.from_environment()


def store_for(database: str, settings: Settings) -> BatchStore:
    return BatchStore(
        lambda: psycopg.connect(database, options="-c role=realtime_svc"),
        window_minutes=settings.window_minutes,
        threshold=settings.saturation_threshold,
    )


def observe(database: str) -> dict[str, object]:
    with psycopg.connect(database, autocommit=True) as conn:
        stored = {row[0] for row in conn.execute("SELECT event_id FROM realtime.ingested_events").fetchall()}
        presence = conn.execute("SELECT present FROM realtime.hub_presence WHERE hub_id = %s", (HUB,)).fetchone()
        state = conn.execute(
            "SELECT saturated, crossings FROM realtime.hub_alert_state WHERE hub_id = %s", (HUB,),
        ).fetchone()
        outbox = conn.execute("SELECT event_id, payload FROM realtime.alert_outbox").fetchall()
        entered = conn.execute(
            "SELECT COALESCE(sum(entered), 0) FROM realtime.hub_occupancy_window WHERE hub_id = %s", (HUB,),
        ).fetchone()
    return {
        "stored": stored,
        "present": presence[0] if presence else None,
        "state": state,
        "outbox": outbox,
        "entered": entered[0] if entered else None,
    }


def run_stream(spark: SparkSession, root: Path, store: BatchStore, settings: Settings) -> tuple[list[int], list[int], int]:
    """Un démarrage de la requête (availableNow) ; renvoie les `batch_id` appelés, les lignes reçues par lot et les lignes lues."""
    batch_ids: list[int] = []
    rows_per_batch: list[int] = []

    def consume(micro_batch: DataFrame, batch_id: int) -> None:
        micro_batch.persist()
        try:
            count = micro_batch.count()
            if count:  # Spark ajoute un micro-lot vide quand le watermark avance : sans événement, rien à compter
                batch_ids.append(batch_id)
                rows_per_batch.append(count)
            store.apply(micro_batch)
        finally:
            micro_batch.unpersist()

    query = start_query(
        spark.readStream.text((root / "input").as_uri()),
        consume,
        (root / "checkpoint").as_uri(),
        watermark_minutes=settings.watermark_minutes,
        max_future_minutes=settings.max_future_minutes,
        available_now=True,
    )
    try:
        assert query.awaitTermination(120)
        lines_read = sum(item["numInputRows"] for item in query.recentProgress)
    finally:
        if query.isActive:
            query.stop()
    return batch_ids, rows_per_batch, lines_read


@pytest.mark.parametrize("threshold", ["0.90", "0.85"])
def test_hub_saturates_once_despite_duplicates_restart_and_replayed_batch(
    database: str, spark: SparkSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, threshold: str,
) -> None:
    settings = settings_from_environment(monkeypatch, threshold)
    unique = int(settings.saturation_threshold * CAPACITY)  # 270 à 0,90 ; 255 à 0,85
    assert Decimal(unique) == settings.saturation_threshold * CAPACITY
    lot_1, lot_2 = first_lot(unique), second_lot(unique)
    assert len(set(lot_1) | set(lot_2)) == unique
    assert len(lot_1) + len(lot_2) == unique + INTERNAL_DUPLICATES + REPLAYED_LATER
    store = store_for(database, settings)

    # Premier démarrage : un identifiant de moins que le seuil, doublons dans le même fichier.
    write(tmp_path / "input", "lot-1.json", lot_1)
    batch_ids, rows, lines = run_stream(spark, tmp_path, store, settings)
    below = observe(database)
    print(f"seuil={threshold} démarrage 1 : lignes lues={lines} lot(s)={batch_ids} lignes après dédoublonnage Spark={rows}")
    assert lines == len(lot_1) and rows == [unique - 1]
    assert below["stored"] == {known_id(i) for i in range(1, unique)}
    assert (below["present"], below["entered"], below["state"], below["outbox"]) == (unique - 1, unique - 1, (False, 0), [])

    # Arrêt, puis redémarrage depuis le checkpoint : l'identifiant manquant et des rejeux du lot précédent.
    write(tmp_path / "input", "lot-2.json", lot_2)
    batch_ids, rows, lines = run_stream(spark, tmp_path, store, settings)
    crossed = observe(database)
    print(f"seuil={threshold} démarrage 2 : lignes lues={lines} lot(s)={batch_ids} lignes après dédoublonnage Spark={rows}")
    assert lines == len(lot_2) and rows == [1]
    assert crossed["stored"] == {known_id(i) for i in range(1, unique + 1)}
    assert (crossed["present"], crossed["entered"], crossed["state"]) == (unique, unique, (True, 1))
    outbox = crossed["outbox"]
    assert isinstance(outbox, list) and len(outbox) == 1
    alert_id, alert = outbox[0]
    assert alert_id == uuid5(NAMESPACE_URL, f"market:hub-alert:{HUB}:1")
    assert alert["payload"] == {
        "hub_id": HUB, "occupancy": unique / CAPACITY, "threshold": float(settings.saturation_threshold),
        "present": unique, "capacity": CAPACITY,
    }

    # Arrêt brutal entre la fin du lot 2 et l'enregistrement de son acquittement : Spark rejoue le lot 2 (même batch_id).
    # On efface l'acquittement du lot 2 et de tout micro-lot vide postérieur : Spark rejoue alors le lot 2 tel quel.
    last = batch_ids[-1]
    for kind, first in (("commits", last), ("offsets", last + 1)):
        for entry in (tmp_path / "checkpoint" / kind).iterdir():
            number = entry.name.removeprefix(".").split(".")[0]
            if number.isdigit() and int(number) >= first:
                entry.unlink()
    replayed_ids, replayed_rows, _ = run_stream(spark, tmp_path, store, settings)
    print(f"seuil={threshold} rejeu du lot 2 depuis le checkpoint : lot(s)={replayed_ids} lignes={replayed_rows}")
    assert replayed_ids == batch_ids
    assert observe(database) == crossed

    # Rejeu complet des mêmes identifiants dans un nouveau fichier, après un nouvel arrêt.
    write(tmp_path / "input", "lot-3.json", sorted(set(lot_1) | set(lot_2)))
    batch_ids, rows, lines = run_stream(spark, tmp_path, store, settings)
    print(f"seuil={threshold} rejeu complet : lignes lues={lines} lot(s)={batch_ids} lignes après dédoublonnage Spark={rows}")
    assert lines == unique
    assert observe(database) == crossed


def test_two_store_instances_replaying_applied_batches_change_nothing(
    database: str, spark: SparkSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = settings_from_environment(monkeypatch, "0.90")
    unique = int(settings.saturation_threshold * CAPACITY)
    lot_1, lot_2 = first_lot(unique), second_lot(unique)

    before_restart = store_for(database, settings)
    before_restart.apply(frame(spark, lot_1))
    before_restart.apply(frame(spark, lot_2))
    applied = observe(database)
    assert applied["stored"] == {known_id(i) for i in range(1, unique + 1)}
    assert (applied["present"], applied["state"]) == (unique, (True, 1))
    assert len(applied["outbox"]) == 1  # type: ignore[arg-type]

    # Nouvelle instance, comme après un redémarrage du pilote : Spark rejoue des lots déjà appliqués.
    after_restart = store_for(database, settings)
    for replay in (lot_2, lot_1, list(chain(lot_1, lot_2))):
        after_restart.apply(frame(spark, replay))
        assert observe(database) == applied
    alerts = len(applied["outbox"])  # type: ignore[arg-type]
    print(f"deux instances : présence={applied['present']} alertes={alerts} rejeux sans effet")


def test_285_events_with_15_controlled_duplicates_raise_one_alert_on_a_capacity_of_300(
    database: str, spark: SparkSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scénario annoncé dans le dossier : 285 identifiants distincts, 15 rejoués, hub de capacité 300, seuil 0,90."""
    settings = settings_from_environment(monkeypatch, "0.90")
    store = store_for(database, settings)
    distinct = list(range(1, 286))
    stream = distinct + distinct[:15]  # 300 lignes reçues, dont 15 doublons exacts
    for start in range(0, len(stream), 100):  # trois lots de 100 lignes, comme trois micro-lots successifs
        store.apply(frame(spark, stream[start:start + 100]))

    seen = observe(database)
    assert seen["stored"] == {known_id(i) for i in distinct}, "identifiants attendus = identifiants enregistrés"
    assert (seen["present"], seen["entered"]) == (285, 285), "les 15 doublons ne comptent pas"
    assert seen["state"] == (True, 1), "un seul franchissement, malgré 15 événements au-dessus du seuil de 270"
    assert len(seen["outbox"]) == 1  # type: ignore[arg-type]
    store.apply(frame(spark, stream))  # rejeu complet des 300 lignes
    assert observe(database) == seen
    print("285 événements distincts + 15 doublons : présence=285, une alerte, rejeu complet sans effet")


