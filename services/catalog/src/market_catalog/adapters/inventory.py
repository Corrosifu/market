"""Client HTTP de l'inventaire, avec le rôle réservé aux appels interservices."""
from __future__ import annotations

import asyncio
import json
import logging
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from urllib.parse import quote, urlencode, urlsplit

from market_catalog.domain.model import StockDeletionConflict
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
from pydantic import BaseModel, Field, ValidationError

logger = logging.getLogger(__name__)

_SOCKET_TIMEOUT = 1.0
_CALL_TIMEOUT = 1.5


class InventoryRefused(Exception):
    """L'inventaire a rejeté la requête."""


class InventoryUnavailable(Exception):
    """L'inventaire a répondu en erreur serveur."""


_FAILURES = (OSError, HTTPException, CallTimeoutError, InventoryUnavailable)
_READ_FAILURES = (*_FAILURES, InventoryRefused, CircuitOpenError, BulkheadFullError, ValidationError)


class StockItem(BaseModel):
    sku: str
    available: int = Field(strict=True, ge=0)


class StockBatch(BaseModel):
    items: list[StockItem]


class InventoryClient:
    def __init__(self, base_url: str) -> None:
        url = urlsplit(base_url)
        if url.scheme not in {"http", "https"} or url.hostname is None:
            raise ValueError("INVENTORY_URL doit être une URL HTTP(S)")
        self._host = url.hostname
        self._port = url.port
        self._connection = HTTPSConnection if url.scheme == "https" else HTTPConnection
        self._path = url.path.rstrip("/") + "/v1/inventory"
        self._retry = RetryPolicy(retry_on=_FAILURES)
        # Un échec de PUT peut ouvrir le circuit principal. La compensation garde son propre circuit.
        self._delete_breaker = CircuitBreaker("inventory-delete", failure_threshold=3, reset_timeout_seconds=10,
                                              failure_types=_FAILURES)
        # Le circuit principal est celui publié pour la dépendance.
        self._breaker = CircuitBreaker("inventory", failure_threshold=3, reset_timeout_seconds=10,
                                       failure_types=_FAILURES)
        self._bulkhead = Bulkhead("inventory", max_concurrent=10, max_queue=20)

    def _request(self, method: str, path: str, body: bytes | None) -> bytes:
        connection = self._connection(self._host, self._port, timeout=_SOCKET_TIMEOUT)
        headers = {"X-User-Id": "catalog", "X-User-Role": Role.SERVICE_ACCOUNT}
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            connection.request(method, path, body=body, headers=headers)
            with connection.getresponse() as response:
                if method == "DELETE" and response.status == 404:
                    return b""
                if method == "DELETE" and response.status == 409:
                    raise StockDeletionConflict
                if response.status >= 500:
                    raise InventoryUnavailable(f"inventaire HTTP {response.status}")
                if not 200 <= response.status < 300:
                    raise InventoryRefused(f"inventaire HTTP {response.status}")
                return response.read() if method == "GET" else b""
        finally:
            connection.close()

    async def _call(self, method: str, suffix: str, body: bytes | None = None) -> bytes:
        return await call_resilient(
            lambda: asyncio.to_thread(self._request, method, self._path + suffix, body),
            idempotent=True, timeout_seconds=_CALL_TIMEOUT, retry=self._retry,
            breaker=self._breaker, bulkhead=self._bulkhead,
        )

    async def put_stock(self, sku: str, available: int, seller_id: str) -> None:
        body = json.dumps({"available": available, "seller_id": seller_id}).encode("utf-8")
        await self._call("PUT", "/" + quote(sku, safe=""), body)

    async def delete_stock(self, sku: str) -> None:
        path = self._path + "/" + quote(sku, safe="")

        async def attempt() -> bytes:
            return await self._delete_breaker.call(
                lambda: with_timeout(lambda: asyncio.to_thread(self._request, "DELETE", path, None), _CALL_TIMEOUT),
            )

        await self._bulkhead.call(lambda: self._retry.call(attempt, idempotent=True, target=self._breaker.name))

    async def stock_by_sku(self, skus: list[str]) -> dict[str, int] | None:
        if not skus:
            return {}
        try:
            # Le catalogue renvoie 50 produits au plus, soit une page d'inventaire.
            query = urlencode({"skus": ",".join(skus), "limit": len(skus)})
            batch = StockBatch.model_validate_json(await self._call("GET", "?" + query))
        except _READ_FAILURES as err:
            logger.warning("lecture de l'inventaire impossible : %s", type(err).__name__)
            return None
        return {item.sku: item.available for item in batch.items}
