import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from market_dashboard_api.adapters.http import SourceUnavailable

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Sample[T]:
    value: T
    read_at: float


class PollingRead[T]:
    """Partage la dernière lecture complète entre les routes REST et les connexions SSE."""

    def __init__(self, name: str, read: Callable[[], Awaitable[T]], period: float, clock: Callable[[], float],
                 *, retain_on_failure: bool = True) -> None:
        self._name = name
        self._read = read
        self._period = period
        self._clock = clock
        self._retain_on_failure = retain_on_failure
        self._lock = asyncio.Lock()
        self._last_attempt: float | None = None
        self._attempts = 0
        self._first_attempt = asyncio.Event()
        self.sample: Sample[T] | None = None

    async def refresh(self, *, fresh: bool = False) -> None:
        previous = self._attempts
        async with self._lock:
            if self._last_attempt is not None:
                already_refreshed = self._attempts != previous
                within_period = self._clock() - self._last_attempt < self._period
                if already_refreshed or (within_period and not fresh):
                    return
            sample = self.sample if self._retain_on_failure else None
            try:
                sample = Sample(await self._read(), self._clock())
            except SourceUnavailable as exc:
                logger.warning("lecture dashboard indisponible : %s", exc)
            except Exception as exc:
                # Le message de l'exception et sa trace peuvent contenir des données client.
                logger.error("échec inattendu de lecture dashboard (%s, %s)", self._name, type(exc).__name__)
            finally:
                self.sample = sample
                self._last_attempt = self._clock()
                self._attempts += 1
                self._first_attempt.set()

    async def poll(self) -> None:
        while True:
            await self.refresh()
            await asyncio.sleep(self._period)

    async def initialized(self) -> None:
        await self._first_attempt.wait()

    def value_or(self, default: T) -> T:
        return default if self.sample is None else self.sample.value

    def require(self, source: str) -> T:
        if self.sample is None:
            raise SourceUnavailable(source)
        return self.sample.value
