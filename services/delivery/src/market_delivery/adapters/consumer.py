"""Dédoublonnage transactionnel, puis acquittement Kafka ; aucune E/S native sur asyncio."""
import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Annotated, ClassVar, Literal, Protocol, cast
from uuid import UUID

from confluent_kafka import Consumer, KafkaError
from market_delivery.application.service import DeliveryService
from market_delivery.domain.model import Event, InconsistentOccupancy, Outcome, Status
from market_delivery.validation import HUB_ID_MAX_LENGTH, NoNulText
from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy.exc import DataError, DBAPIError

logger = logging.getLogger(__name__)


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shipment_id: NoNulText = Field(min_length=1)
    status: Status
    hub_id: NoNulText | None = None
    occupancy_delta: int | None = Field(default=None, strict=True, ge=-1, le=1)
    source_event_id: NoNulText | None = None


def date_string(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Date ISO exigée")
    return value


def alert_date_string(value: object) -> str:
    value = date_string(value)
    if not value.endswith(("Z", "+00:00")):
        raise ValueError("Date ISO UTC exigée")
    return value


def utc(value: datetime) -> datetime:
    if value.utcoffset() != timedelta(0):
        raise ValueError("Date UTC exigée")
    return value


UtcDate = Annotated[datetime, BeforeValidator(date_string), AfterValidator(utc)]
AlertDate = Annotated[datetime, BeforeValidator(alert_date_string), AfterValidator(utc)]


class BaseEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: UUID
    occurred_at: UtcDate
    schema_version: Literal[1]

    @field_validator("schema_version", mode="before")
    @classmethod
    def version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise ValueError("Version entière 1 exigée")
        return value

class Envelope(BaseEnvelope):
    event_type: Literal["ShipmentStatusChanged"]
    payload: Payload


class AlertPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hub_id: NoNulText = Field(max_length=HUB_ID_MAX_LENGTH)
    occupancy: float = Field(strict=True, ge=0, allow_inf_nan=False)
    threshold: float = Field(strict=True, ge=0, le=1)
    present: int | None = Field(default=None, strict=True)
    capacity: int | None = Field(default=None, strict=True, gt=0)
    window_start: AlertDate | None = None
    window_end: AlertDate | None = None

    @field_validator("present", "capacity", "window_start", "window_end", mode="before")
    @classmethod
    def nonnull(cls, value: object) -> object:
        if value is None:
            raise ValueError("Valeur requise si le champ est présent")
        return value


class AlertEnvelope(BaseEnvelope):
    event_type: Literal["HubSaturationAlert"]
    occurred_at: AlertDate
    payload: AlertPayload


class MessageLike(Protocol):
    def value(self) -> bytes | None: ...
    def error(self) -> object | None: ...


class ConsumerLike(Protocol):
    def subscribe(self, topics: list[str]) -> None: ...
    def poll(self, timeout: float) -> MessageLike | None: ...
    def commit(self, *, message: MessageLike, asynchronous: bool) -> object: ...
    def close(self) -> None: ...


def create_consumer(config: dict[str, object]) -> ConsumerLike:
    return cast(ConsumerLike, Consumer(config, logger=logger))


def poll(consumer: ConsumerLike) -> tuple[MessageLike | None, bytes | None, object | None]:
    message = consumer.poll(1.0)
    if message is None:
        return None, None, None
    return message, message.value(), message.error()


class KafkaConsumer[MessageEnvelope: BaseEnvelope](ABC):
    topic: ClassVar[str]
    group: ClassVar[str]
    topic_options: ClassVar[dict[str, object]] = {}
    wait_for_topic: ClassVar[bool] = False
    schema: type[MessageEnvelope]

    def __init__(self, service: DeliveryService, bootstrap_servers: str, *,
                 factory: Callable[[dict[str, object]], ConsumerLike] = create_consumer) -> None:
        self.service, self.factory = service, factory
        self.unreadable_messages = 0
        self.rejected_events = 0
        self.application_errors = 0
        self.transient_errors = 0
        self.config: dict[str, object] = {
            "bootstrap.servers": bootstrap_servers, "group.id": self.group, "auto.offset.reset": "earliest",
            "enable.auto.commit": False, "enable.auto.offset.store": False, "socket.timeout.ms": 2000,
            **self.topic_options,
        }

    @abstractmethod
    async def apply(self, envelope: MessageEnvelope) -> Outcome | None: ...

    async def process(self, wire: bytes | None, acknowledge: Callable[[], Awaitable[None]]) -> None:
        try:
            if wire is None:
                raise ValueError("Message sans contenu")
            envelope = self.schema.model_validate_json(wire)
        except (ValidationError, ValueError):
            self.unreadable_messages += 1
            logger.warning("message hors contrat ignoré ; compteur=%d", self.unreadable_messages)
        else:
            try:
                outcome = await self.apply(envelope)
            except (InconsistentOccupancy, DBAPIError) as error:
                if isinstance(error, DBAPIError) and not isinstance(error, DataError):
                    state = getattr(error.orig, "sqlstate", None)
                    if not isinstance(state, str) or not state.startswith("22"):
                        raise  # Connexion, deadlock, erreur inconnue : laisser Kafka rejouer.
                self.application_errors += 1
                logger.error("événement empoisonné ignoré après rollback ; event_id=%s erreur=%s compteur=%d",
                             envelope.event_id, type(error).__name__, self.application_errors)
            else:
                if outcome is not None and outcome.code != 200:
                    self.rejected_events += 1
                    logger.warning("événement refusé ; event_id=%s code=%d compteur=%d",
                                   envelope.event_id, outcome.code, self.rejected_events)
        # Succès commité, message hors contrat, ou erreur déterministe après rollback : acquitter.
        await acknowledge()

    async def run(self, stop: asyncio.Event) -> None:
        report_trace = True
        while not stop.is_set():
            consumer: ConsumerLike | None = None
            try:
                consumer = await asyncio.to_thread(self.factory, self.config)
                await asyncio.to_thread(consumer.subscribe, [self.topic])
                while not stop.is_set():
                    message, wire, error = await asyncio.to_thread(poll, consumer)
                    if message is None:
                        continue
                    if error is not None:
                        if (self.wait_for_topic and isinstance(error, KafkaError) and not error.fatal()
                                and error.code() in (KafkaError.UNKNOWN_TOPIC_OR_PART, KafkaError._UNKNOWN_TOPIC)):
                            continue
                        raise RuntimeError("Kafka indisponible ou topic non encore créé")

                    async def acknowledge(current: ConsumerLike = consumer, msg: MessageLike = message) -> None:
                        await asyncio.to_thread(current.commit, message=msg, asynchronous=False)

                    await self.process(wire, acknowledge)
                    report_trace = True
            except Exception:
                self.transient_errors += 1
                if report_trace:
                    logger.exception("consommation interrompue ; reprise depuis le dernier offset commité ; "
                                     "compteur=%d", self.transient_errors)
                    report_trace = False
                else:
                    logger.warning("consommation interrompue ; reprise depuis le dernier offset commité ; compteur=%d",
                                   self.transient_errors)
            finally:
                if consumer is not None:
                    try:
                        await asyncio.to_thread(consumer.close)
                    except Exception:
                        logger.exception("fermeture du consommateur en échec")
            if not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=1.0)
                except TimeoutError:
                    pass


class EventConsumer(KafkaConsumer[Envelope]):
    topic = "shipments.events"
    group = "delivery"
    schema = Envelope

    async def apply(self, envelope: Envelope) -> Outcome:
        payload = envelope.payload
        return await self.service.apply_event(Event(
            str(envelope.event_id), payload.shipment_id, payload.status, envelope.occurred_at,
            payload.hub_id, payload.occupancy_delta, payload.source_event_id))


class AlertConsumer(KafkaConsumer[AlertEnvelope]):
    topic = "hubs.alerts"
    group = "delivery-alerts"
    schema = AlertEnvelope
    wait_for_topic = True
    topic_options = {"topic.metadata.refresh.interval.ms": 5000, "allow.auto.create.topics": False}

    async def apply(self, envelope: AlertEnvelope) -> None:
        await self.service.apply_alert(envelope.event_id, envelope.payload.hub_id)
