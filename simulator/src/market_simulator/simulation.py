"""Bruit reproductible, rythme d'arrivée et publication avec horloge injectable."""
import logging
import math
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from itertools import batched
from random import Random
from typing import Protocol

from market_simulator.events import Event, Source

logger = logging.getLogger(__name__)


class Publisher(Protocol):
    def send(self, event: Event) -> None: ...
    def finish(self) -> None: ...


@dataclass(frozen=True)
class Noise:
    duplicate_rate: float = 0
    max_delay_seconds: float = 0
    shuffle: bool = False

    def __post_init__(self) -> None:
        if not math.isfinite(self.duplicate_rate) or not 0 <= self.duplicate_rate <= 1:
            raise ValueError("Taux de doublons attendu entre 0 et 1")
        if not math.isfinite(self.max_delay_seconds) or self.max_delay_seconds < 0:
            raise ValueError("Retard maximal fini et positif ou nul exigé")


@dataclass
class Counters:
    ignored: int = 0


@dataclass(frozen=True)
class Summary:
    published: int
    duplicates: int
    ignored: int


@dataclass(frozen=True, slots=True)
class Emission:
    source: Source
    at: float
    delay: float
    duplicate: bool


def _schedule(source: Iterable[Source], speed: float) -> Iterator[Emission]:
    first = None
    for item in source:
        if first is None:
            first = item.received_at
        yield Emission(item, max(0.0, (item.received_at - first).total_seconds() / speed), 0, item.duplicate)


def _perturb(source: Iterable[Emission], noise: Noise, rng: Random) -> Iterator[Emission]:
    # Désordre local par blocs bornés : ne jamais retenir le paquet entier en mémoire.
    for batch in batched(source, 512):
        messages = []
        for item in batch:
            messages.append(replace(item, delay=rng.uniform(0, noise.max_delay_seconds)))
            if rng.random() < noise.duplicate_rate:
                messages.append(replace(item, delay=rng.uniform(0, noise.max_delay_seconds), duplicate=True))
        if noise.shuffle:
            slots = [item.at for item in messages]
            rng.shuffle(messages)
            messages = [replace(item, at=at) for item, at in zip(messages, slots, strict=True)]
        yield from messages


def simulate(source: Iterable[Source], publisher: Publisher, *, rng: Random, noise: Noise = Noise(),
             speed: float = 60, counters: Counters | None = None,
             clock: Callable[[], float] = time.monotonic,
             sleep: Callable[[float], None] = time.sleep) -> Summary:
    if not math.isfinite(speed) or speed <= 0:
        raise ValueError("Vitesse finie strictement positive exigée")
    counters = counters if counters is not None else Counters()
    iterator = iter(source)
    published = duplicates = 0
    started = None
    try:
        for item in _perturb(_schedule(iterator, speed), noise, rng):
            if started is None:
                started = clock()  # Le tri préalable du CSV ne consomme pas le temps du rejeu.
            remaining = started + item.at + item.delay - clock()
            if remaining > 0:
                sleep(remaining)
            publisher.send(item.source.event)
            published += 1
            duplicates += int(item.duplicate)
            logger.debug("message envoyé ; event_id=%s message_id=%s arrival_sequence=%d "
                         "transport_delay_injected=%s retard_ajouté=%s",
                         item.source.event.event_id, item.source.message_id, item.source.arrival_sequence,
                         item.source.transport_delay_injected, item.delay)
        publisher.finish()  # Sans tous les accusés du broker, aucun résumé de succès n'est rendu.
    finally:
        close = getattr(iterator, "close", None)
        if close is not None:
            close()
    return Summary(published, duplicates, counters.ignored)
