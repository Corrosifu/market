import json
from random import Random

import pytest
from market_simulator.events import lifecycle
from market_simulator.kafka import KafkaPublisher


@pytest.mark.parametrize("failure", [False, True])
def test_kafka_publisher_uses_shipment_key_and_requires_broker_ack(instant, failure):
    calls = []
    callbacks = []
    configs = []

    class Producer:
        def produce(self, topic, *, key, value, on_delivery):
            calls.append((topic, key, value))
            callbacks.append(on_delivery)

        def poll(self, timeout):
            return 0

        def flush(self, timeout):
            for callback in callbacks:
                callback("refus du broker" if failure else None, object())
            return 0

    def factory(config):
        configs.append(config)
        return Producer()

    publisher = KafkaPublisher("unused:9092", factory=factory)
    event = next(lifecycle(["shipment-a"], Random(1), now=lambda: instant))  # noqa: S311 -- Simulation.
    publisher.send(event.event)
    assert calls[0][:2] == ("shipments.events", b"shipment-a")
    assert json.loads(calls[0][2]) == event.event.envelope()
    assert configs[0]["enable.idempotence"] is True and configs[0]["acks"] == "all"
    if failure:
        with pytest.raises(RuntimeError, match="refus du broker"):
            publisher.finish()
    else:
        publisher.finish()
