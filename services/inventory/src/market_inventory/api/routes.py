import logging
from dataclasses import asdict
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.security import HTTPBearer
from market_common.roles import INTERNAL_READERS, STOCK_WRITERS, has_role
from market_inventory.application.ports import Inventory
from market_inventory.domain.model import InvalidReservation, Line, ReservationConflict, Status, UnknownReservation
from pydantic import BaseModel, Field

# Déclare `securitySchemes` et `security` dans l'OpenAPI ; ne refuse jamais lui-même (`auto_error=False`) :
# le jeton est vérifié par le gateway, les rôles par les gardes de ce module.
bearer = HTTPBearer(auto_error=False, description=(
    "Jeton JWT RS256. Il est vérifié par le gateway (auth_request vers le service auth) ; le service ne lit que "
    "X-User-Id et X-User-Role posés par le gateway et applique lui-même ses règles de rôle."
))

INTERNAL_ROUTE = (
    "Route interne, appelée par order sur le réseau compose : le gateway la refuse (404) et le service ne lit "
    "aucune identité, donc aucun schéma de sécurité n'est déclaré."
)

router = APIRouter()
logger = logging.getLogger(__name__)

# Bornes communes avec le lot de prix du catalogue et les lignes de commande.
MAX_SKU_LENGTH = 64
MAX_SKU_BATCH_SIZE = 50
MAX_SKUS_QUERY_LENGTH = MAX_SKU_BATCH_SIZE * (MAX_SKU_LENGTH + 1) - 1


class ReservationLine(BaseModel):
    sku: str = Field(min_length=1, max_length=MAX_SKU_LENGTH)
    quantity: int = Field(strict=True, ge=1, le=2147483647)


class ReservationRequest(BaseModel):
    order_id: str = Field(min_length=1)
    lines: Annotated[list[ReservationLine], Field(min_length=1, max_length=MAX_SKU_BATCH_SIZE)]


class ReservedReservationLine(ReservationLine):
    seller_id: str | None


class ReservationResponse(BaseModel):
    order_id: str
    status: Status
    lines: list[ReservedReservationLine]


class StockResponse(BaseModel):
    sku: str
    available: int
    reserved: int


class StockList(BaseModel):
    items: list[StockResponse]
    total: int


StockText = Annotated[str, Field(min_length=1, pattern=r"^[^\u0000]+$")]
StockSku = Annotated[StockText, Field(max_length=MAX_SKU_LENGTH)]


class StockUpdate(BaseModel):
    available: int = Field(strict=True, ge=0, le=2147483647)
    seller_id: StockText | None = None


ACCESS_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"description": "Identité absente"},
    403: {"description": "Rôle insuffisant"},
}


def identity_role(
    x_user_id: Annotated[str | None, Header()] = None,
    x_user_role: Annotated[str | None, Header()] = None,
) -> str:
    if not x_user_id or not x_user_role:
        raise HTTPException(401, "Identité absente")
    return x_user_role


IdentityRole = Annotated[str, Depends(identity_role)]


def internal_reader(role: IdentityRole) -> None:
    if not has_role(role, INTERNAL_READERS):
        raise HTTPException(403, "Rôle insuffisant")


def stock_writer(role: IdentityRole) -> None:
    if not has_role(role, STOCK_WRITERS):
        raise HTTPException(403, "Rôle insuffisant")


def repository(request: Request) -> Inventory:
    return cast(Inventory, request.app.state.inventory)


@router.post(
    "/v1/reservations",
    status_code=201,
    description=INTERNAL_ROUTE,
    response_model=ReservationResponse,
    responses={409: {"description": "Stock insuffisant ou réservation incompatible"}},
)
async def reserve(body: ReservationRequest, request: Request) -> dict[str, object]:
    try:
        result = await repository(request).reserve(body.order_id, tuple(Line(x.sku, x.quantity) for x in body.lines))
    except InvalidReservation as error:
        raise HTTPException(422, str(error)) from error
    except ReservationConflict as error:
        raise HTTPException(409, str(error)) from error
    return asdict(result)


async def finish(order_id: str, status: Status, request: Request) -> Response:
    try:
        await repository(request).finish(order_id, status)
    except UnknownReservation as error:
        raise HTTPException(404, "Réservation inconnue") from error
    except ReservationConflict as error:
        raise HTTPException(409, str(error)) from error
    return Response(status_code=204)


@router.post(
    "/v1/reservations/{order_id}/confirm",
    status_code=204,
    description=INTERNAL_ROUTE,
    responses={404: {"description": "Réservation inconnue"}, 409: {"description": "Déjà libérée"}},
)
async def confirm(order_id: str, request: Request) -> Response:
    return await finish(order_id, Status.CONFIRMED, request)


@router.post(
    "/v1/reservations/{order_id}/release", status_code=204, description=INTERNAL_ROUTE,
    responses={409: {"description": "Déjà confirmée"}},
)
async def release(order_id: str, request: Request) -> Response:
    return await finish(order_id, Status.RELEASED, request)


@router.get(
    "/v1/inventory", dependencies=[Depends(internal_reader), Depends(bearer)], response_model=StockList,
    responses=ACCESS_ERRORS,
)
async def list_stock(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=9223372036854775807)] = 0,
    skus: Annotated[
        Annotated[StockText, Field(max_length=MAX_SKUS_QUERY_LENGTH)] | None,
        Query(description=(
            f"Au plus {MAX_SKU_BATCH_SIZE} SKU séparés par des virgules, {MAX_SKU_LENGTH} caractères maximum par SKU"
        )),
    ] = None,
) -> dict[str, object]:
    if skus is not None and skus.count(",") >= MAX_SKU_BATCH_SIZE:
        raise HTTPException(422, f"{MAX_SKU_BATCH_SIZE} SKU au plus sont autorisés")
    sku_filter = None if skus is None else [value.strip() for value in skus.split(",")]
    if sku_filter is not None:
        if not all(sku_filter):
            raise HTTPException(422, "SKU vides interdits")
        if any(len(sku) > MAX_SKU_LENGTH for sku in sku_filter):
            raise HTTPException(422, f"Chaque SKU doit contenir au plus {MAX_SKU_LENGTH} caractères")
    items, total = await repository(request).list_stock(limit, offset, sku_filter)
    return {"items": [asdict(item) for item in items], "total": total}


@router.get(
    "/v1/inventory/{sku}", dependencies=[Depends(internal_reader), Depends(bearer)], response_model=StockResponse,
    responses={**ACCESS_ERRORS, 404: {"description": "Stock inconnu"}},
)
async def stock(sku: StockSku, request: Request) -> dict[str, object]:
    result = await repository(request).stock(sku)
    if result is None:
        raise HTTPException(404, "Stock inconnu")
    return asdict(result)


@router.put(
    "/v1/inventory/{sku}", dependencies=[Depends(stock_writer), Depends(bearer)], response_model=StockResponse,
    responses=ACCESS_ERRORS,
)
async def put_stock(sku: StockSku, body: StockUpdate, request: Request) -> dict[str, object]:
    result = await repository(request).set_stock(sku, body.available, body.seller_id)
    logger.info("stock_updated", extra={"stock_update": {
        "user_id": request.headers["x-user-id"],
        "sku": result.sku,
        "available_after": result.available,
    }})
    return asdict(result)


@router.delete(
    "/v1/inventory/{sku}", dependencies=[Depends(stock_writer), Depends(bearer)], status_code=204,
    responses={**ACCESS_ERRORS, 404: {"description": "Stock inconnu"}, 409: {"description": "Stock déjà réservé"}},
)
async def delete_stock(sku: StockSku, request: Request) -> Response:
    try:
        deleted = await repository(request).delete_stock(sku)
    except ReservationConflict as error:
        raise HTTPException(409, str(error)) from error
    if not deleted:
        raise HTTPException(404, "Stock inconnu")
    return Response(status_code=204)
