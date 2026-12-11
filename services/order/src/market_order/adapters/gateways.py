import logging
from dataclasses import replace
from decimal import Decimal
from itertools import batched
from typing import Literal
from urllib.parse import quote

import httpx
from market_common.roles import Role
from market_order.adapters.dependencies import UNAVAILABLE, AttemptEvidence, Dependency
from market_order.domain.models import CatalogUnavailable, DependencyUnavailable, InvalidOrder, PaymentOutcome, Saga
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# Limites du contrat GET /v1/catalog/prices.
CATALOG_BATCH_SIZE = 50
CATALOG_SKU_LENGTH = 64


class CatalogPrice(BaseModel):
    sku: str
    title: str | None = None  # ignoré par prices ; lu par titles
    amount: Decimal = Field(gt=0, max_digits=19, decimal_places=2)
    currency: Literal["GBP"]


class CatalogPrices(BaseModel):
    items: list[CatalogPrice]


def usable_in_url(sku: str) -> bool:
    return bool(sku) and sku.strip() == sku and len(sku) <= CATALOG_SKU_LENGTH and "," not in sku and "\x00" not in sku


class HttpCatalog:
    def __init__(self, dependency: Dependency) -> None:
        self.dependency = dependency

    async def _quote(self, skus: tuple[str, ...]) -> list[CatalogPrice]:
        """Interroge GET /v1/catalog/prices par lots ; chaque SKU doit être déjà valide pour l'URL."""
        headers = {"X-User-Id": "order", "X-User-Role": Role.SERVICE_ACCOUNT}
        quoted: dict[str, CatalogPrice] = {}
        for batch in batched(skus, CATALOG_BATCH_SIZE):
            try:
                response = await self.dependency.get("/v1/catalog/prices", {"skus": ",".join(batch)}, headers)
                response.raise_for_status()
                items = CatalogPrices.model_validate_json(response.content).items
            except (*UNAVAILABLE, ValueError, httpx.HTTPStatusError) as error:
                raise CatalogUnavailable("Prix du catalogue indisponibles") from error
            requested = set(batch)
            for item in items:
                if item.sku not in requested or item.sku in quoted:
                    raise CatalogUnavailable("Prix du catalogue incohérents")
                quoted[item.sku] = item
        return list(quoted.values())

    async def prices(self, skus: tuple[str, ...]) -> dict[str, Decimal]:
        if not all(usable_in_url(sku) for sku in skus):
            raise InvalidOrder("SKU incompatible avec la recherche de prix du catalogue")
        return {item.sku: item.amount for item in await self._quote(skus)}

    async def titles(self, skus: tuple[str, ...]) -> dict[str, str]:
        """Titres connus du catalogue ; un SKU inutilisable dans l'URL est écarté au lieu de lever."""
        usable = tuple(dict.fromkeys(sku for sku in skus if usable_in_url(sku)))
        return {item.sku: item.title for item in await self._quote(usable) if item.title is not None}


class HttpInventory:
    def __init__(self, dependency: Dependency) -> None:
        self.dependency = dependency

    async def reserve(self, saga: Saga) -> bool:
        try:
            response = await self.dependency.post(
                "/v1/reservations",
                {
                    "order_id": saga.order_id,
                    "lines": [{"sku": item.sku, "quantity": item.quantity} for item in saga.lines],
                },
                {},
            )
        except UNAVAILABLE as error:
            raise DependencyUnavailable("Réservation indisponible") from error
        if response.status_code == 409:
            return False
        if response.status_code != 201:
            raise DependencyUnavailable("Réponse de réservation inexploitable")
        try:
            body = response.json()
        except ValueError as error:
            raise DependencyUnavailable("Corps de réservation inexploitable") from error
        if not isinstance(body, dict) or body.get("status") != "RESERVED":
            raise DependencyUnavailable("La réservation n'est pas dans l'état RESERVED")
        quantities: dict[str, int] = {}
        for item in saga.lines:
            quantities[item.sku] = quantities.get(item.sku, 0) + item.quantity
        sellers: dict[str, str | None] = {}
        rows = body.get("lines")
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                sku, seller, quantity = row.get("sku"), row.get("seller_id"), row.get("quantity")
                if not isinstance(sku, str) or sku not in quantities:
                    continue
                if sku in sellers:
                    sellers[sku] = None
                else:
                    sellers[sku] = (seller.strip() if isinstance(seller, str) and seller.strip()
                                    and type(quantity) is int and quantity == quantities[sku] else None)
        # Conserver les lignes initiales (y compris les SKU répétés), enrichies par le résultat normalisé.
        saga.lines = tuple(replace(item, seller_id=sellers.get(item.sku)) for item in saga.lines)
        return True

    async def _finish(self, saga: Saga, operation: str) -> bool:
        try:
            response = await self.dependency.post(
                f"/v1/reservations/{quote(saga.order_id, safe='')}/{operation}", None, {}
            )
        except UNAVAILABLE:
            return False
        return response.status_code == 204

    async def confirm(self, saga: Saga) -> bool:
        return await self._finish(saga, "confirm")

    async def release(self, saga: Saga) -> bool:
        return await self._finish(saga, "release")


class HttpPayment:
    def __init__(self, dependency: Dependency, environment: str) -> None:
        self.dependency = dependency
        self.environment = environment

    async def pay(self, saga: Saga) -> PaymentOutcome:
        headers = {"Idempotency-Key": saga.order_id}
        if self.environment == "local" and saga.simulate_failure:
            headers["X-Simulate-Failure"] = "payment"
        evidence = AttemptEvidence()
        try:
            response = await self.dependency.post(
                "/v1/payments",
                {
                    "order_id": saga.order_id,
                    "amount": format(saga.total, ".2f"),
                    "currency": "GBP",
                },
                headers,
                evidence,
            )
        except UNAVAILABLE:
            return PaymentOutcome.UNKNOWN if evidence.uncertain else PaymentOutcome.NOT_SENT
        try:
            body = response.json()
            if response.status_code == 201 and body.get("status") == "CAPTURED" and body.get("payment_id"):
                return PaymentOutcome.CAPTURED
            if response.status_code == 402 and body.get("status") == "DECLINED":
                return PaymentOutcome.DECLINED
        except (ValueError, AttributeError):
            pass
        return PaymentOutcome.UNKNOWN


class HttpDelivery:
    def __init__(self, dependency: Dependency) -> None:
        self.dependency = dependency

    async def create(self, saga: Saga) -> bool:
        try:
            response = await self.dependency.post("/v1/shipments", {
                "order_id": saga.order_id, "customer_id": saga.customer_id,
                "lines": [{"sku": item.sku, "quantity": item.quantity, "seller_id": item.seller_id}
                          for item in saga.lines],
            }, {})
        except UNAVAILABLE:
            return False
        if 400 <= response.status_code < 500:
            logger.error("delivery incohérent : refus %d ; order_id=%s", response.status_code, saga.order_id)
            return False
        if response.status_code != 201:
            return False
        try:
            body = response.json()
        except ValueError:
            logger.error("réponse delivery illisible ; order_id=%s", saga.order_id)
            return False
        sellers = {line.seller_id for line in saga.lines}
        valid = (isinstance(body, list) and len(body) == len(sellers) and bool(body)
                 and all(isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"].strip()
                         and row.get("order_id") == saga.order_id and isinstance(row.get("seller_id"), str)
                         for row in body)
                 and {row["seller_id"] for row in body} == sellers
                 and len({row["id"] for row in body}) == len(sellers))
        if not valid:
            logger.error("réponse delivery incohérente ; order_id=%s", saga.order_id)
        return valid
