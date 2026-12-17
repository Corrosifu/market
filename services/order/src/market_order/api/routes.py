from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPBearer
from market_common.roles import CUSTOMERS, INTERNAL_READERS, ORDER_CREATORS, SERVICE_ACCOUNTS
from market_order.application.best_sellers import best_sellers as rank_best_sellers
from market_order.application.order_titles import with_titles
from market_order.application.ports import Catalog, Orders
from market_order.application.saga import OrderService
from market_order.domain.models import BodyMismatch, CatalogUnavailable, Conflict, InvalidOrder, Line, OwnershipLost
from pydantic import AfterValidator, AwareDatetime, BaseModel, Field


def in_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


UtcDatetime = Annotated[AwareDatetime, AfterValidator(in_utc)]


class OrderLineBase(BaseModel):
    sku: str = Field(min_length=1)
    quantity: int = Field(strict=True, ge=1, le=2147483647)


class OrderLineRequest(OrderLineBase):
    sku: str = Field(min_length=1, max_length=64)


class OrderLine(OrderLineBase):
    unit_price_gbp: Annotated[str, Field(pattern=r"^\d+\.\d{2}$")] | None = None
    title: str | None = None


class OrderRequest(BaseModel):
    lines: list[OrderLineRequest] = Field(min_length=1, max_length=50)


class OrderReply(BaseModel):
    id: str
    status: Literal["CONFIRMED", "CANCELLED"]


class UnavailableReply(BaseModel):
    id: str
    status: Literal["PENDING", "CANCELLED"]
    detail: str


class CatalogUnavailableReply(BaseModel):
    detail: str


class OrderView(BaseModel):
    id: str
    status: Literal["PENDING", "CONFIRMED", "CANCELLED"]
    lines: list[OrderLine]
    total_gbp: str
    created_at: UtcDatetime
    customer_id: str | None = Field(
        default=None, exclude_if=lambda value: value is None,
        description="Renvoyé uniquement aux comptes de service.",
    )


class OrderPage(BaseModel):
    items: list[OrderView]
    total: int


class HourlyOrders(BaseModel):
    hour: UtcDatetime
    orders: int


class OrderSummary(BaseModel):
    orders_total: int
    orders_today: int
    revenue_gbp: str
    hourly: list[HourlyOrders]
    payment_failure_rate_percent: float | None
    units_per_hour_by_sku: dict[str, float]
    sales_window_hours: int = Field(ge=1)


class BestSellerItem(BaseModel):
    rank: int = Field(ge=1)
    sku: str
    units_sold: int
    title: str | None


class BestSellers(BaseModel):
    window_days: int
    generated_at: UtcDatetime
    synthetic_data: bool
    items: list[BestSellerItem]


def identity(x_user_id: Annotated[str | None, Header()] = None) -> str:
    if not x_user_id:
        raise HTTPException(401, "Identité requise")
    return x_user_id


def require_creator(
    customer: Annotated[str, Depends(identity)],
    x_user_role: Annotated[str | None, Header()] = None,
) -> str:
    if x_user_role not in ORDER_CREATORS:
        raise HTTPException(403, "Rôle insuffisant")
    return customer


class OrderRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()
        if "POST" not in (self.methods or ()):
            return handle

        async def authorize_then_parse(request: Request) -> Response:
            # FastAPI décode le JSON avant de résoudre les dépendances de la route.
            require_creator(identity(request.headers.get("X-User-Id")), request.headers.get("X-User-Role"))
            return await handle(request)

        return authorize_then_parse


# Déclare `securitySchemes` et `security` dans l'OpenAPI ; ne refuse jamais lui-même (`auto_error=False`) :
# le jeton est vérifié par le gateway, les rôles par les gardes de ce module.
bearer = HTTPBearer(auto_error=False, description=(
    "Jeton JWT RS256. Il est vérifié par le gateway (auth_request vers le service auth) ; le service ne lit que "
    "X-User-Id et X-User-Role posés par le gateway et applique lui-même ses règles de rôle."
))

router = APIRouter(prefix="/v1/orders", tags=["orders"], route_class=OrderRoute)


@router.post(
    "",
    status_code=201,
    dependencies=[Depends(bearer)],
    response_model=OrderReply,
    responses={
        400: {"description": "Clé requise"},
        401: {"description": "Identité requise"},
        403: {"description": "Rôle insuffisant"},
        409: {"description": "Commande en cours ou stock indisponible"},
        503: {
            "description": "Dépendance indisponible, expéditions non créées ou issue non établie",
            "model": UnavailableReply | CatalogUnavailableReply,
        },
    },
)
async def create(
    body: OrderRequest,
    request: Request,
    customer: Annotated[str, Depends(require_creator)],
    idempotency_key: Annotated[str | None, Header()] = None,
    x_simulate_failure: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    if not idempotency_key:
        raise HTTPException(400, "Idempotency-Key requise")
    service = cast(OrderService, request.app.state.service)
    try:
        result = await service.create(
            customer,
            idempotency_key,
            tuple(Line(item.sku, item.quantity) for item in body.lines),
            x_simulate_failure == "payment",
        )
    except CatalogUnavailable as error:
        raise HTTPException(503, str(error)) from error
    except (BodyMismatch, InvalidOrder) as error:
        raise HTTPException(422, str(error)) from error
    except (Conflict, OwnershipLost) as error:
        raise HTTPException(409, "Commande en cours") from error
    return JSONResponse(status_code=result.code, content=result.body)


def read_scope(
    customer: Annotated[str, Depends(identity)],
    x_user_role: Annotated[str | None, Header()] = None,
) -> str | None:
    if x_user_role in INTERNAL_READERS:
        return None
    if x_user_role in CUSTOMERS:
        return customer
    raise HTTPException(403, "Rôle insuffisant")


@router.get(
    "",
    dependencies=[Depends(bearer)],
    response_model=OrderPage,
    responses={401: {"description": "Identité requise"}, 403: {"description": "Rôle insuffisant"}},
)
async def list_orders(
    request: Request,
    customer_scope: Annotated[str | None, Depends(read_scope)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
    x_user_role: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    repository = cast(Orders, request.app.state.orders)
    return await repository.list_orders(
        customer_scope, limit, offset, include_customer_id=x_user_role in SERVICE_ACCOUNTS,
    )


def require_internal_reader(
    _user_id: Annotated[str, Depends(identity)],
    x_user_role: Annotated[str | None, Header()] = None,
) -> None:
    if x_user_role not in INTERNAL_READERS:
        raise HTTPException(403, "Rôle insuffisant")


@router.get(
    "/summary",
    dependencies=[Depends(require_internal_reader), Depends(bearer)],
    response_model=OrderSummary,
    responses={401: {"description": "Identité requise"}, 403: {"description": "Rôle insuffisant"}},
)
async def summary(request: Request) -> dict[str, object]:
    repository = cast(Orders, request.app.state.orders)
    return await repository.summary()


@router.get(
    "/best-sellers",
    response_model=BestSellers,
    description=(
        "Route publique : aucune identité lue, aucune donnée personnelle. La fenêtre se termine à la dernière "
        "commande confirmée. Les titres viennent du catalogue et valent null s'il est indisponible."
    ),
)
async def best_sellers(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> dict[str, object]:
    return await rank_best_sellers(
        cast(Orders, request.app.state.orders), cast(Catalog, request.app.state.catalog), limit, days,
        synthetic_data=cast(bool, request.app.state.data_is_synthetic),
    )


@router.get(
    "/{order_id}",
    dependencies=[Depends(bearer)],
    response_model=OrderView,
    responses={
        401: {"description": "Identité requise"},
        403: {"description": "Rôle insuffisant"},
        404: {"description": "Commande inconnue"},
    },
)
async def get(
    order_id: str,
    request: Request,
    customer_scope: Annotated[str | None, Depends(read_scope)],
    x_user_role: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    repository = cast(Orders, request.app.state.orders)
    order = await repository.get(order_id, customer_scope, include_customer_id=x_user_role in SERVICE_ACCOUNTS)
    if order is None:
        raise HTTPException(404, "Commande inconnue")
    catalog = getattr(request.app.state, "catalog", None)
    return order if catalog is None else await with_titles(order, cast(Catalog, catalog))
