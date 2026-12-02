"""Producteur idempotent, file bornée et résultat annoncé seulement après les ACK."""
import json
import logging
import time
from collections.abc import Callable
from typing import Protocol, cast

from confluent_kafka import Producer

from market_simulator.events import Event

logger = logging.getLogger(__name__)


class ProducerLike(Protocol):
    def produce(self, topic: str, *, key: bytes, value: bytes,
                on_delivery: Callable[[object | None, object], None]) -> None: ...
    def poll(self, timeout: float) -> int: ...
    def flush(self, timeout: float) -> int: ...


def create_producer(config: dict[str, object]) -> ProducerLike:
    return cast(ProducerLike, Producer(config, logger=logger))


class KafkaPublisher:
    def __init__(self, bootstrap_servers: str, *,
                 factory: Callable[[dict[str, object]], ProducerLike] = create_producer) -> None:
        self.factory = factory
        self.config: dict[str, object] = {
            "bootstrap.servers": bootstrap_servers, "enable.idempotence": True, "acks": "all",
            "message.timeout.ms": 30000, "socket.timeout.ms": 2000, "queue.buffering.max.messages": 10000,
        }
        self.producer: ProducerLike | None = None
        self.error: str | None = None
        self.queued = self.delivered = 0

    def _delivery(self, error: object | None, message: object) -> None:
        if error is None:
            self.delivered += 1
        else:
            self.error = str(error)

    def _check(self) -> None:
        if self.error is not None:
            raise RuntimeError("Publication Kafka échouée : " + self.error)

    def send(self, event: Event) -> None:
        self._check()
        if self.producer is None:
            self.producer = self.factory(self.config)
        content = json.dumps(event.envelope(), ensure_ascii=False, allow_nan=False).encode("utf-8")
        deadline = time.monotonic() + 30
        while True:
            try:
                self.producer.produce("shipments.events", key=event.shipment_id.encode("utf-8"),
                                      value=content, on_delivery=self._delivery)
                self.queued += 1
                break
            except BufferError as error:
                if time.monotonic() >= deadline:
                    raise RuntimeError("File Kafka pleine après 30 secondes") from error
                self.producer.poll(0.1)
                self._check()
        self.producer.poll(0)
        self._check()

    def finish(self) -> None:
        if self.producer is None:
            return
        pending = self.producer.flush(30)
        self._check()
        if pending or self.delivered != self.queued:
            raise RuntimeError(f"Kafka n'a pas confirmé tous les messages : {self.delivered}/{self.queued}")
