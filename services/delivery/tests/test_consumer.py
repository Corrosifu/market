import asyncio
import json
import logging
from uuid import uuid4

import pytest
from confluent_kafka import KafkaError
from market_delivery.adapters.consumer import AlertConsumer, EventConsumer
from market_delivery.application.service import DeliveryService
from market_delivery.domain.model import InconsistentOccupancy, Line, Status
from sqlalchemy.exc import DataError, DBAPIError

pytestmark = pytest.mark.anyio


def message(shipment_id, **overrides):
    value = {"event_id": str(uuid4()), "event_type": "ShipmentStatusChanged", "schema_version": 1,
             "occurred_at": "2026-11-24T00:00:00Z", "payload": {"shipment_id": shipment_id, "status": "PICKING"}}
    value.update(overrides)
    return json.dumps(value).encode()


async def test_consumer_commits_offset_only_after_transaction(repository):
    service = DeliveryService(repository)
    shipment = (await service.create("o", "c", (Line("sku", 1, "seller"),)))[0]["id"]
    consumer = EventConsumer(service, "unused:9092")
    committed = []

    async def ack():
        assert repository.shipments[shipment].status == Status.PICKING
        assert len(repository.outcomes) == 1
        committed.append(repository.commits)

    wire = message(shipment)
    repository.fail_commit = True
    with pytest.raises(RuntimeError, match="commit"):
        await consumer.process(wire, ack)
    assert not committed and not repository.outcomes
    assert repository.shipments[shipment].status == Status.CREATED
    repository.fail_commit = False
    await consumer.process(wire, ack)
    assert committed == [2]  # Création puis transaction de l'événement, déjà commitées avant l'ack.
    await consumer.process(wire, ack)
    assert len(committed) == 2 and len(repository.events[shipment]) == 2


@pytest.mark.parametrize("wire", [
    b"not-json", message("s", schema_version=True),
    message("s\x00"),
    message("s", payload={"shipment_id": "s", "status": "PICKING", "hub_id": "h\x00"}),
    message("s", payload={"shipment_id": "s", "status": "PICKING", "source_event_id": "source\x00"}),
    message("s", payload={"shipment_id": "s", "status": "RETURN_PROCESSED"}),
    message("s", occurred_at="2026-05-01T00:00:00"),
    message("s", payload={"shipment_id": "s", "status": "PICKING", "occupancy_delta": True}),
])
async def test_unreadable_message_is_counted_and_skipped(repository, wire, caplog):
    consumer = EventConsumer(DeliveryService(repository), "unused:9092")
    committed = []

    async def ack():
        committed.append(True)

    await consumer.process(wire, ack)
    assert committed == [True] and consumer.unreadable_messages == 1
    assert repository.commits == 0 and not repository.outcomes
    assert "hors contrat" in caplog.text


class PostgresDataFailure(Exception):
    sqlstate = "22021"  # asyncpg expose sa classe 22 via DBAPIError, pas toujours DataError.


@pytest.mark.parametrize("error", [
    InconsistentOccupancy("Occupation incohérente"),
    DataError("statement", {}, ValueError("invalid data")),
    DBAPIError("statement", {}, PostgresDataFailure("invalid encoding")),
])
async def test_deterministic_application_failure_is_counted_and_acknowledged(repository, monkeypatch, caplog, error):
    service = DeliveryService(repository)
    shipment = (await service.create("o", "c", (Line("sku", 1, "seller"),)))[0]["id"]
    consumer = EventConsumer(service, "unused:9092")
    apply = service.apply_event
    calls, committed = [], []

    async def fail_once(event):
        calls.append(event.event_id)
        if len(calls) == 1:
            raise error
        return await apply(event)

    async def ack():
        committed.append(True)

    monkeypatch.setattr(service, "apply_event", fail_once)
    wire = message(shipment)
    await consumer.process(wire, ack)
    assert len(calls) == 1 and committed == [True]  # Pas de boucle sur le message empoisonné.
    assert consumer.application_errors == 1 and json.loads(wire)["event_id"] in caplog.text
    assert repository.shipments[shipment].status == Status.CREATED and not repository.outcomes
    await consumer.process(message(shipment), ack)
    assert committed == [True, True] and repository.shipments[shipment].status == Status.PICKING


async def test_transient_database_failure_keeps_offset_for_replay(repository, monkeypatch):
    class ConnectionFailure(Exception):
        sqlstate = "08006"

    service = DeliveryService(repository)
    shipment = (await service.create("o", "c", (Line("sku", 1, "seller"),)))[0]["id"]
    consumer = EventConsumer(service, "unused:9092")
    apply, committed = service.apply_event, []

    async def unavailable(event):
        raise DBAPIError("statement", {}, ConnectionFailure("connection lost"), connection_invalidated=True)

    async def ack():
        committed.append(True)

    monkeypatch.setattr(service, "apply_event", unavailable)
    wire = message(shipment)
    with pytest.raises(DBAPIError):
        await consumer.process(wire, ack)
    assert not committed and not consumer.application_errors and not repository.outcomes
    monkeypatch.setattr(service, "apply_event", apply)
    await consumer.process(wire, ack)
    assert committed == [True] and repository.shipments[shipment].status == Status.PICKING


async def test_repeated_kafka_failures_log_one_trace_then_warning(repository, caplog):
    stop, calls = asyncio.Event(), []

    def unavailable(config):
        calls.append(config)
        if len(calls) == 2:
            stop.set()
        raise OSError("broker indisponible")

    await EventConsumer(DeliveryService(repository), "unused:9092", factory=unavailable).run(stop)
    records = [record for record in caplog.records if "consommation interrompue" in record.message]
    assert len(calls) == len(records) == 2
    assert records[0].exc_info and records[1].levelname == "WARNING" and records[1].exc_info is None


async def test_alert_marks_hub_saturated_once(repository, caplog):
    service = DeliveryService(repository)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    hub_id = "HUB-TEST-10"
    event_id = str(uuid4())
    wire = json.dumps({
        "event_id": event_id, "event_type": "HubSaturationAlert", "schema_version": 1,
        "occurred_at": "2026-11-24T00:00:00Z", "payload": {"hub_id": hub_id, "occupancy": 0.9, "threshold": 0.85},
    }).encode()

    class Message:
        def __init__(self, body, error=None):
            self.body, self.failure = body, error

        def value(self):
            return self.body

        def error(self):
            return self.failure

    unread_topic = Message(None, KafkaError(KafkaError.UNKNOWN_TOPIC_OR_PART))
    alert = Message(wire)
    kafka = iter([unread_topic, None, alert, alert])
    offsets, configs = [], []
    closed = []

    class Client:
        def subscribe(self, topics):
            assert topics == ["hubs.alerts"]

        def poll(self, timeout):
            return next(kafka)

        def commit(self, *, message, asynchronous):
            assert message is alert and asynchronous is False
            assert repository.hubs[hub_id].status == "SATURATED"
            assert repository.commits == 2 * (len(offsets) + 1)
            offsets.append(message)
            if len(offsets) == 2:
                loop.call_soon_threadsafe(stop.set)

        def close(self):
            closed.append(True)

    client = Client()

    def factory(config):
        configs.append(config)
        return client

    async def unexpected_ack():
        pytest.fail("Un rollback ne doit pas acquitter l'alerte")

    consumer = AlertConsumer(service, "unused:9092", factory=factory)
    repository.fail_commit = True
    with pytest.raises(RuntimeError, match="commit"):
        await consumer.process(wire, unexpected_ack)
    assert repository.hubs[hub_id].status == "OPEN" and not repository.processed_alerts
    repository.fail_commit = False

    await asyncio.wait_for(consumer.run(stop), timeout=3)
    assert len(configs) == 1 and closed == [True]
    assert configs[0]["group.id"] == "delivery-alerts"
    assert configs[0]["auto.offset.reset"] == "earliest"
    assert configs[0]["enable.auto.commit"] is False and configs[0]["enable.auto.offset.store"] is False
    assert 0 < configs[0]["topic.metadata.refresh.interval.ms"] <= 5000
    assert repository.processed_alerts == {event_id: hub_id}
    assert repository.saturation_updates == [hub_id]
    assert consumer.transient_errors == 0 and not caplog.records


async def test_unreadable_alert_is_counted_and_skipped(repository, caplog):
    consumer = AlertConsumer(DeliveryService(repository), "unused:9092")
    acknowledged = []

    async def ack():
        acknowledged.append(True)

    await consumer.process(b"not-json", ack)
    wire = json.dumps({
        "event_id": str(uuid4()), "event_type": "HubSaturationAlert", "schema_version": 1,
        "occurred_at": "2026-11-24T00:00:00Z", "payload": {"hub_id": "H" * 65, "occupancy": 0.9, "threshold": 0.85},
    }).encode()
    await consumer.process(wire, ack)
    assert acknowledged == [True, True] and consumer.unreadable_messages == 2
    assert repository.commits == 0
    assert "hors contrat" in caplog.text


async def test_alert_for_unknown_hub_warns_without_logging_message(repository, caplog):
    service = DeliveryService(repository)
    consumer = AlertConsumer(service, "unused:9092")
    shipment = (await service.create("o", "c", (Line("sku", 1, "seller"),)))[0]["id"]
    before = await repository.promises(shipment)
    event_id, hub_id = str(uuid4()), "H" * 64
    wire = json.dumps({
        "event_id": event_id, "event_type": "HubSaturationAlert", "schema_version": 1,
        "occurred_at": "2026-11-24T00:00:00Z", "payload": {"hub_id": hub_id, "occupancy": 0.9, "threshold": 0.85},
    }).encode()
    acknowledged = []

    async def ack():
        assert repository.commits == 2
        acknowledged.append(True)

    await consumer.process(wire, ack)

    assert acknowledged == [True] and consumer.unreadable_messages == 0
    assert repository.processed_alerts == {event_id: hub_id}
    assert not repository.saturation_updates
    assert await repository.promises(shipment) == before
    assert [record.levelno for record in caplog.records] == [logging.WARNING]
    assert "hub inconnu" in caplog.text
    assert hub_id not in caplog.text and event_id not in caplog.text and "0.85" not in caplog.text


async def test_alert_revision_failure_preserves_saturation_and_offset_for_replay(repository, monkeypatch):
    class LockTimeout(Exception):
        sqlstate = "55P03"

    service = DeliveryService(repository)
    consumer = AlertConsumer(service, "unused:9092")
    shipment = (await service.create("o", "c", (Line("sku", 1, "seller"),)))[0]
    hub_id, event_id = shipment["hub_id"], uuid4()
    wire = json.dumps({
        "event_id": str(event_id), "event_type": "HubSaturationAlert", "schema_version": 1,
        "occurred_at": "2026-11-24T00:00:00Z", "payload": {"hub_id": hub_id, "occupancy": 0.9, "threshold": 0.85},
    }).encode()
    acknowledged = []
    revise = repository.revise_hub_promises
    failure = DBAPIError("INSERT", {}, LockTimeout("Délai de verrou dépassé"))

    async def fail_revision(event_id, hub_id):
        await revise(event_id, hub_id)
        raise failure

    async def ack():
        acknowledged.append(True)

    monkeypatch.setattr(repository, "revise_hub_promises", fail_revision)
    with pytest.raises(DBAPIError) as error:
        await consumer.process(wire, ack)
    assert error.value is failure
    assert not acknowledged
    assert (await service.hub(hub_id))["status"] == "SATURATED"
    assert repository.processed_alerts == {str(event_id): hub_id}
    assert [promise.version for promise in await repository.promises(shipment["id"])] == [1]

    monkeypatch.setattr(repository, "revise_hub_promises", revise)
    await consumer.process(wire, ack)
    assert acknowledged == [True] and repository.saturation_updates == [hub_id]
    assert [promise.source_event_id for promise in await repository.promises(shipment["id"])] == [None, event_id]
