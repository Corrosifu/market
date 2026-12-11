"""Courses PostgreSQL réelles sur une base jetable, migrée jusqu'à delivery_0004."""
import asyncio
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from market_delivery.adapters.postgres import PostgresDelivery, PostgresTransaction
from market_delivery.application.service import DeliveryService
from market_delivery.domain.model import Event, Line, Status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

pytestmark = [pytest.mark.live, pytest.mark.anyio]
LINES = (Line("sku", 1, "seller"),)


@pytest.fixture
async def postgres_hub():
    url = os.environ.get("MARKET_DELIVERY_TEST_DB_URL")
    if not url:
        pytest.fail("MARKET_DELIVERY_TEST_DB_URL doit désigner une base PostgreSQL jetable et migrée")
    engine = create_async_engine(url)
    # Ce hub précède les hubs de démonstration dans l'ordre de l'affectation automatique.
    hub_id = "000-S9-" + str(uuid4())
    params = {"hub": hub_id}
    try:
        async with engine.begin() as conn:
            await conn.execute(text("""INSERT INTO delivery.hubs (hub_id, name, kind, assignable)
                VALUES (:hub, :hub, 'LOCAL', true)"""), params)
            await conn.execute(text("""INSERT INTO delivery.hub_occupancy (hub_id, capacity, occupied)
                VALUES (:hub, 10, 0)"""), params)
        yield engine, hub_id
    finally:
        try:
            async with engine.begin() as conn:
                # Rendre les places prises sur un autre hub si l'affectation a régressé.
                await conn.execute(text("""UPDATE delivery.hub_occupancy AS occupancy
                    SET occupied = occupancy.occupied - assigned.count
                    FROM (
                        SELECT hub_id, count(*)::integer AS count FROM delivery.shipments
                        WHERE order_id LIKE :orders AND hub_id <> :hub AND status NOT IN ('DELIVERED', 'RETURNED')
                        GROUP BY hub_id
                    ) AS assigned WHERE occupancy.hub_id = assigned.hub_id"""), params | {"orders": hub_id + "/%"})
                for statement in (
                    "DELETE FROM delivery.processed_events WHERE shipment_id IN "
                    "(SELECT id FROM delivery.shipments WHERE order_id LIKE :orders)",
                    "DELETE FROM delivery.shipment_events WHERE shipment_id IN "
                    "(SELECT id FROM delivery.shipments WHERE order_id LIKE :orders)",
                    "DELETE FROM delivery.shipment_items WHERE shipment_id IN "
                    "(SELECT id FROM delivery.shipments WHERE order_id LIKE :orders)",
                    "DELETE FROM delivery.shipments WHERE order_id LIKE :orders",
                    "DELETE FROM delivery.processed_alerts WHERE hub_id = :hub",
                    "DELETE FROM delivery.hub_occupancy WHERE hub_id = :hub",
                    "DELETE FROM delivery.hubs WHERE hub_id = :hub",
                ):
                    await conn.execute(text(statement), params | {"orders": hub_id + "/%"})
        finally:
            await engine.dispose()


async def wait_for_blocked_session(conn, blocker_pid):
    """Relâcher le verrou seulement quand PostgreSQL confirme qu'une autre session l'attend."""
    query = text("""SELECT EXISTS (
        SELECT 1 FROM pg_stat_activity
        WHERE wait_event_type = 'Lock' AND :pid = ANY(pg_blocking_pids(pid))
    )""")
    while True:
        blocked = await conn.scalar(query, {"pid": blocker_pid})
        await conn.rollback()  # Reprendre un instantané de pg_stat_activity au prochain sondage.
        if blocked:
            return
        await asyncio.sleep(0.02)


async def test_saturation_revises_creation_committed_after_alert_started(postgres_hub, monkeypatch):
    engine, hub_id = postgres_hub
    service = DeliveryService(PostgresDelivery(engine))
    created, release = asyncio.Event(), asyncio.Event()
    insert_promise = PostgresTransaction.insert_promise

    async def hold_creation(tx, shipment_id, promise):
        nonlocal creator_pid
        await insert_promise(tx, shipment_id, promise)
        creator_pid = await tx.connection.scalar(text("SELECT pg_backend_pid()"))
        created.set()
        await release.wait()

    creator_pid = None
    monkeypatch.setattr(PostgresTransaction, "insert_promise", hold_creation)
    event_id = uuid4()
    async with engine.connect() as observer, asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        creation = tasks.create_task(service.create(hub_id + "/create", "customer", LINES))
        await created.wait()
        alert = tasks.create_task(service.apply_alert(event_id, hub_id))
        await wait_for_blocked_session(observer, creator_pid)
        assert not alert.done()
        release.set()

    [shipment] = creation.result()
    assert shipment["hub_id"] == hub_id
    detail = await service.detail(shipment["id"], "customer", "client")
    initial, revision = detail["promises"]
    assert revision.version == 2 and revision.reason == "HUB_SATURATED" and revision.source_event_id == event_id
    assert (revision.promised_from, revision.promised_to, revision.basis_n) == (
        initial.promised_from, initial.promised_to, initial.basis_n,
    )

    await service.apply_alert(event_id, hub_id)
    await service.apply_alert(uuid4(), hub_id)
    assert (await service.detail(shipment["id"], "customer", "client"))["promises"] == [initial, revision]


async def test_saturation_commits_while_shipment_event_holds_its_lock(postgres_hub, monkeypatch):
    engine, hub_id = postgres_hub
    service = DeliveryService(PostgresDelivery(engine))
    closed = (await service.create(hub_id + "/closed", "customer", LINES))[0]
    open_shipment = (await service.create(hub_id + "/open", "customer", LINES))[0]
    assert closed["hub_id"] == open_shipment["hub_id"] == hub_id
    for status in (Status.PICKING, Status.PACKED, Status.HANDED_TO_CARRIER, Status.IN_TRANSIT, Status.AT_HUB,
                   Status.OUT_FOR_DELIVERY):
        event = Event(str(uuid4()), closed["id"], status, datetime.now(UTC))
        assert (await service.apply_event(event)).code == 200

    locked, release = asyncio.Event(), asyncio.Event()
    read_shipment = PostgresTransaction.shipment
    event_pid = None

    async def hold_shipment(tx, shipment_id, *, lock=False):
        nonlocal event_pid
        shipment = await read_shipment(tx, shipment_id, lock=lock)
        if lock and shipment_id == closed["id"]:
            event_pid = await tx.connection.scalar(text("SELECT pg_backend_pid()"))
            locked.set()
            await release.wait()
        return shipment

    monkeypatch.setattr(PostgresTransaction, "shipment", hold_shipment)
    delivery = Event(str(uuid4()), closed["id"], Status.DELIVERED, datetime.now(UTC))
    alert_id = uuid4()
    async with engine.connect() as observer, asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        status_event = tasks.create_task(service.apply_event(delivery))
        await locked.wait()
        alert = tasks.create_task(service.apply_alert(alert_id, hub_id))
        await wait_for_blocked_session(observer, event_pid)
        assert (await service.hub(hub_id))["status"] == "SATURATED"
        assert not alert.done() and not status_event.done()
        release.set()

    assert status_event.result().code == 200
    assert (await service.hub(hub_id))["occupied"] == 1
    delivered = await service.detail(closed["id"], "customer", "client")
    revised = await service.detail(open_shipment["id"], "customer", "client")
    assert delivered["status"] == "DELIVERED"
    assert [promise.version for promise in delivered["promises"]] == [1]
    assert [promise.source_event_id for promise in revised["promises"]] == [None, alert_id]
