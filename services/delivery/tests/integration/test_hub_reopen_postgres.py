"""Réouverture d'un hub saturé, sur un vrai PostgreSQL jetable (DELIVERY_REOPEN_TEST_DB_URL, base sans données utiles).

Le test crée les deux tables de `delivery` qu'il utilise, avec le DDL de la migration 0001 (contraintes comprises).
Il ne doit jamais viser la base de la pile de démonstration : il refuse une URL qui n'est pas en boucle locale ou sur
un hôte `ec1-*`.
"""

import os

import pytest
from market_delivery.adapters.postgres import PostgresTransaction
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

pytestmark = [pytest.mark.live, pytest.mark.anyio]


@pytest.fixture
async def engine():
    url = os.environ.get("DELIVERY_REOPEN_TEST_DB_URL")
    if not url:
        pytest.fail("DELIVERY_REOPEN_TEST_DB_URL est exigée (PostgreSQL jetable)")
    if not any(marker in url for marker in ("@127.0.0.1", "@localhost", "@ec1-")):
        pytest.fail("refus : l'URL ne vise pas une base jetable locale ou ec1-*")
    engine = create_async_engine(url)
    async with engine.begin() as connection:
        await connection.execute(text("DROP SCHEMA IF EXISTS delivery CASCADE"))
        await connection.execute(text("CREATE SCHEMA delivery"))
        await connection.execute(text("""CREATE TABLE delivery.hubs (
            hub_id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
            assignable BOOLEAN NOT NULL DEFAULT true)"""))
        await connection.execute(text("""CREATE TABLE delivery.hub_occupancy (
            hub_id TEXT PRIMARY KEY REFERENCES delivery.hubs(hub_id), capacity INTEGER NOT NULL CHECK (capacity > 0),
            occupied INTEGER NOT NULL CHECK (occupied >= 0) CHECK (occupied <= capacity),
            status TEXT NOT NULL DEFAULT 'OPEN', updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"""))
        await connection.execute(text("INSERT INTO delivery.hubs VALUES ('H', 'test', 'LOCAL', true)"))
        await connection.execute(text(
            "INSERT INTO delivery.hub_occupancy (hub_id, capacity, occupied, status) "
            "VALUES ('H', 100, 95, 'SATURATED')"))
    yield engine
    async with engine.begin() as connection:
        await connection.execute(text("DROP SCHEMA delivery CASCADE"))
    await engine.dispose()


async def release(engine, times: int) -> list[tuple[int, str]]:
    seen = []
    for _ in range(times):
        async with engine.begin() as connection:
            await PostgresTransaction(connection, 0.80).release_place("H")
            row = (await connection.execute(text(
                "SELECT occupied, status FROM delivery.hub_occupancy WHERE hub_id = 'H'"))).one()
            seen.append((row.occupied, row.status))
    return seen


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def test_saturated_hub_reopens_only_below_the_reopen_ratio(engine):
    seen = await release(engine, 17)  # 95 -> 78
    assert seen[0] == (94, "SATURATED")  # première libération : toujours saturé (hystérésis)
    assert seen[14] == (80, "SATURATED")  # 80 % pile : pas encore rouvert (seuil strict)
    assert seen[15] == (79, "OPEN")  # sous 80 % : rouvert
    assert seen[16] == (78, "OPEN")


async def test_open_hub_is_never_modified_by_a_release(engine):
    async with engine.begin() as connection:
        await connection.execute(text("UPDATE delivery.hub_occupancy SET status = 'OPEN', occupied = 10"))
    assert (await release(engine, 1))[0] == (9, "OPEN")
