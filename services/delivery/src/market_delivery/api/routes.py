from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer
from market_common.roles import CUSTOMERS, INTERNAL_READERS, LOGISTICS_WRITERS, has_role
from market_delivery.application.service import DeliveryService
from market_delivery.domain.model import Event, Line, OrderShipmentState, Promise, Status
from market_delivery.validation import HUB_ID_MAX_LENGTH, NoNulText
from pydantic import BaseModel, ConfigDict, Field, field_validator

# Déclare `securitySchemes` et `security` dans l'OpenAPI ; ne refuse jamais lui-même (`auto_error=False`) :
# le jeton est vérifié par le gateway, les rôles par les gardes de ce module.
bearer = HTTPBearer(auto_error=False, description=(
    "Jeton JWT RS256. Il est vérifié par le gateway (auth_request vers le service auth) ; le service ne lit que "
    "X-User-Id et X-User-Role posés par le gateway et applique lui-même ses règles de rôle."
))

router = APIRouter()

INTERNAL_ROUTE = (
    "Route interne, appelée par order sur le réseau compose : le gateway la refuse (404) et le service ne lit "
    "aucune identité, donc aucun schéma de sécurité n'est déclaré."
)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ShipmentLine(Input):
    sku: NoNulText = Field(min_length=1)
    seller_id: NoNulText = Field(min_length=1)
    quantity: int = Field(strict=True, ge=1, le=2147483647)


class Creation(Input):
    order_id: NoNulText = Field(min_length=1)
    customer_id: NoNulText = Field(min_length=1)
    lines: Annotated[list[ShipmentLine], Field(min_length=1)]


class EventInput(Input):
    event_id: UUID
    status: Status
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    hub_id: NoNulText | None = None

    @field_validator("occurred_at")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        if value.utcoffset() != timedelta(0):
            raise ValueError("Horodatage UTC exigé")
        return value


class Assignment(Input):
    shipment_id: NoNulText | None = Field(default=None, min_length=1)


class PreferredAssignment(Input):
    preferred_hub: NoNulText = Field(min_length=1, max_length=HUB_ID_MAX_LENGTH)


class Summary(BaseModel):
    id: str
    order_id: str
    seller_id: str
    status: Status
    hub_id: str | None


class History(BaseModel):
    status: Status
    occurred_at: datetime


class Detail(Summary):
    history: list[History]
    promises: list[Promise]
    basis_label: str


class ShipmentOrderState(BaseModel):
    order_id: str
    state: OrderShipmentState


class ShipmentOrderStates(BaseModel):
    items: list[ShipmentOrderState]


class ShipmentDelay(BaseModel):
    shipment_id: str
    hub_id: str | None
    status: Status
    last_event_at: datetime
    delay_minutes: int


class ShipmentDelays(BaseModel):
    items: list[ShipmentDelay]
    threshold_minutes: int


class HubResponse(BaseModel):
    hub_id: str
    capacity: int
    occupied: int
    status: Literal["OPEN", "SATURATED"]


class HubListItem(BaseModel):
    hub_id: str
    capacity: int
    held: int
    status: Literal["OPEN", "SATURATED"]


class HubList(BaseModel):
    items: list[HubListItem]


class AssignmentResponse(BaseModel):
    hub_id: str
    capacity: int
    occupied: int


class EventResponse(BaseModel):
    id: str
    status: Status


def service(request: Request) -> DeliveryService:
    return cast(DeliveryService, request.app.state.service)


def identity(x_user_id: Annotated[str | None, Header()] = None,
             x_user_role: Annotated[str | None, Header()] = None) -> tuple[str, str]:
    if not x_user_id or not x_user_role:
        raise HTTPException(401, "Identité absente")
    return x_user_id, x_user_role


Identity = Annotated[tuple[str, str], Depends(identity)]
ACCESS_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"description": "Identité absente"},
    403: {"description": "Rôle insuffisant"},
}


def logistics_writer(user: Identity) -> None:
    if not has_role(user[1], LOGISTICS_WRITERS):
        raise HTTPException(403, "Rôle insuffisant")


def internal_reader(user: Identity) -> None:
    if not has_role(user[1], INTERNAL_READERS):
        raise HTTPException(403, "Rôle insuffisant")


def shipment_reader(user: Identity) -> tuple[str, str]:
    if not has_role(user[1], INTERNAL_READERS | CUSTOMERS):
        raise HTTPException(403, "Rôle insuffisant")
    return user


WRITER = [Depends(logistics_writer), Depends(bearer)]
READER = [Depends(internal_reader), Depends(bearer)]


@router.post("/v1/shipments", status_code=201, response_model=list[Summary], description=INTERNAL_ROUTE,
             responses={409: {"description": "Lignes différentes pour la même commande"}})
async def create(body: Creation, request: Request) -> list[dict[str, object]]:
    return await service(request).create(body.order_id, body.customer_id,
                                         tuple(Line(r.sku, r.quantity, r.seller_id) for r in body.lines))


@router.get("/v1/orders/{order_id}/shipments", response_model=list[Summary], dependencies=[Depends(bearer)],
            responses={**ACCESS_ERRORS, 404: {"description": "Invisible ou inconnue"}})
async def shipments(order_id: NoNulText, request: Request,
                    user: Annotated[tuple[str, str], Depends(shipment_reader)]) -> list[dict[str, object]]:
    return await service(request).list_shipments(order_id, *user)


@router.get(
    "/v1/shipments/delays", dependencies=READER, response_model=ShipmentDelays,
    responses=ACCESS_ERRORS,
)
async def delays(
    request: Request,
    threshold_minutes: Annotated[int | None, Query(ge=1, description="Par défaut : SHIPMENT_DELAY_MINUTES")] = None,
) -> dict[str, object]:
    return await service(request).delays(threshold_minutes)


@router.get(
    "/v1/shipments/by-orders", dependencies=READER, response_model=ShipmentOrderStates,
    responses=ACCESS_ERRORS,
)
async def shipments_by_orders(
    request: Request,
    order_ids: Annotated[NoNulText, Query(description="Identifiants séparés par des virgules (50 au plus)")],
) -> dict[str, object]:
    ids = [value.strip() for value in order_ids.split(",")]
    if len(ids) > 50 or not all(ids):
        raise HTTPException(422, "Entre 1 et 50 identifiants non vides sont attendus")
    return {"items": await service(request).states_by_order(ids)}


@router.get("/v1/shipments/{shipment_id}", response_model=Detail, dependencies=[Depends(bearer)],
            responses={**ACCESS_ERRORS, 404: {"description": "Invisible ou inconnue"}})
async def detail(shipment_id: NoNulText, request: Request,
                 user: Annotated[tuple[str, str], Depends(shipment_reader)]) -> dict[str, object]:
    return await service(request).detail(shipment_id, *user)


@router.post("/v1/shipments/{shipment_id}/events", dependencies=WRITER,
             response_model=EventResponse,
             responses={**ACCESS_ERRORS,
                        404: {"description": "Expédition inconnue"}, 409: {"description": "Transition interdite"}})
async def event(shipment_id: NoNulText, body: EventInput, request: Request) -> JSONResponse:
    outcome = await service(request).apply_event(Event(str(body.event_id), shipment_id, body.status,
                                                      body.occurred_at, body.hub_id))
    return JSONResponse(outcome.body, status_code=outcome.code)


@router.post("/v1/hubs/assign", dependencies=WRITER, response_model=AssignmentResponse,
             responses={**ACCESS_ERRORS,
                        404: {"description": "Hub préféré inconnu"}, 409: {"description": "Aucune place disponible"}})
async def assign_preferred(body: PreferredAssignment, request: Request) -> dict[str, object]:
    return await service(request).assign_preferred(body.preferred_hub)


@router.get("/v1/hubs", dependencies=READER, response_model=HubList, responses=ACCESS_ERRORS)
async def hubs(request: Request) -> dict[str, object]:
    return {"items": await service(request).list_hubs()}


@router.get("/v1/hubs/{hub_id}", dependencies=READER, response_model=HubResponse,
            responses={**ACCESS_ERRORS, 404: {"description": "Hub inconnu"}})
async def hub(hub_id: NoNulText, request: Request) -> dict[str, object]:
    return await service(request).hub(hub_id)


@router.post("/v1/hubs/{hub_id}/assign", dependencies=WRITER, response_model=AssignmentResponse,
             responses={**ACCESS_ERRORS, 404: {"description": "Hub ou expédition inconnu"},
                        409: {"description": "Plein, saturé, déjà affectée ou terminale"}})
async def assign(hub_id: NoNulText, request: Request, body: Assignment | None = None) -> dict[str, object]:
    return await service(request).assign(hub_id, None if body is None else body.shipment_id)
