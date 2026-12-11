import asyncio
import time
from collections.abc import Awaitable, Callable
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from urllib.parse import urlencode, urlsplit

from market_common.resilience import (
    Bulkhead,
    BulkheadFullError,
    CallTimeoutError,
    CircuitBreaker,
    CircuitOpenError,
    RetryPolicy,
    call_resilient,
    with_timeout,
)
from market_common.roles import Role
from market_dashboard_api.models import ServiceHealth
from pydantic import BaseModel, ValidationError

type RequestHttp = Callable[[str, dict[str, str]], Awaitable[tuple[int, bytes]]]


class SourceUnavailable(Exception):
    """La source n'a pas fourni un résultat exploitable."""


class SourceResponseError(Exception):
    """La source a répondu avec un statut transitoire."""


TRANSIENT_FAILURES = (OSError, HTTPException, CallTimeoutError, SourceResponseError)
READ_FAILURES = (*TRANSIENT_FAILURES, SourceUnavailable, CircuitOpenError, BulkheadFullError)


def _read(url: str, headers: dict[str, str]) -> tuple[int, bytes]:
    # Même transport que le catalogue : une connexion par appel, sans redirection des en-têtes internes.
    address = urlsplit(url)
    connection_type = HTTPSConnection if address.scheme == "https" else HTTPConnection
    connection = connection_type(address.hostname or "", address.port, timeout=1.0)
    target = address.path + ("?" + address.query if address.query else "")
    try:
        connection.request("GET", target, headers=headers)
        with connection.getresponse() as response:
            return response.status, response.read() if 200 <= response.status < 300 else b""
    finally:
        connection.close()


async def request_http(url: str, headers: dict[str, str]) -> tuple[int, bytes]:
    return await asyncio.to_thread(_read, url, headers)


class HttpSource:
    def __init__(self, name: str, url: str, transport: RequestHttp) -> None:
        address = urlsplit(url)
        if address.scheme not in {"http", "https"} or not address.hostname:
            raise ValueError(f"{name} doit avoir une URL HTTP(S)")
        self.name = name
        self._url = url.rstrip("/")
        self._transport = transport
        self._retry = RetryPolicy(retry_on=TRANSIENT_FAILURES)
        # Une sonde de santé ne modifie pas le circuit des lectures métier.
        self._probe_breaker = CircuitBreaker(f"{name}-probe", failure_threshold=3, reset_timeout_seconds=5,
                                             failure_types=TRANSIENT_FAILURES)
        # Le circuit principal est celui publié pour la dépendance.
        self._breaker = CircuitBreaker(name, failure_threshold=3, reset_timeout_seconds=5,
                                       failure_types=TRANSIENT_FAILURES)
        self._bulkhead = Bulkhead(name, max_concurrent=8)

    async def _get(self, path: str) -> tuple[int, bytes]:
        return await self._transport(
            self._url + path,
            {"X-User-Id": "dashboard-api", "X-User-Role": Role.SERVICE_ACCOUNT},
        )

    async def read[T: BaseModel](self, path: str, model: type[T], **params: str | int) -> T:
        target = path + ("?" + urlencode(params) if params else "")

        async def decode() -> T:
            status, body = await self._get(target)
            if status >= 500 or status == 429:
                raise SourceResponseError(status)
            if not 200 <= status < 300:
                raise SourceUnavailable(self.name)
            try:
                return model.model_validate_json(body)
            except ValidationError:
                # La validation peut contenir des identifiants client, à exclure des journaux et erreurs HTTP.
                raise SourceUnavailable(self.name) from None

        try:
            return await call_resilient(decode, idempotent=True, timeout_seconds=1.5, retry=self._retry,
                                        breaker=self._breaker, bulkhead=self._bulkhead)
        except READ_FAILURES:
            raise SourceUnavailable(self.name) from None

    async def health(self) -> ServiceHealth:
        start = time.monotonic()

        async def attempt() -> tuple[int, bytes]:
            return await self._probe_breaker.call(lambda: with_timeout(lambda: self._get("/readyz"), 1.5))

        try:
            status, _ = await self._bulkhead.call(
                lambda: self._retry.call(attempt, idempotent=True, target=self._breaker.name),
            )
        except READ_FAILURES:
            return ServiceHealth(name=self.name, status="down", latency_ms=None)
        return ServiceHealth(name=self.name, status="ok" if 200 <= status < 300 else "degraded",
                             latency_ms=(time.monotonic() - start) * 1000)
