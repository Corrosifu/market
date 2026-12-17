from asyncio import get_running_loop, sleep, timeout_at
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.security import HTTPBearer
from fastapi.sse import EventSourceResponse
from market_common.roles import ADMINS, INTERNAL_READERS, OVERVIEW_READERS
from market_dashboard_api.application.dashboard import Dashboard, access_matrix
from market_dashboard_api.models import (
    Access,
    DashboardError,
    Delays,
    Hubs,
    Metrics,
    MetricWindow,
    OrderItem,
    Overview,
    Page,
    Services,
    StockItem,
    StreamEvent,
)


def _require(group: frozenset[str]) -> Callable[..., Awaitable[None]]:
    async def guard(
        x_user_id: Annotated[str | None, Header()] = None,
        x_user_role: Annotated[str | None, Header()] = None,
    ) -> None:
        if not x_user_id or not x_user_id.strip():
            raise HTTPException(401, "Identité requise")
        if x_user_role not in group:
            raise HTTPException(403, "Rôle insuffisant")

    return guard


internal = Depends(_require(INTERNAL_READERS))
auth_errors: dict[int | str, dict[str, Any]] = {
    401: {"description": "Identité requise", "model": DashboardError},
    403: {"description": "Rôle insuffisant", "model": DashboardError},
}
# Déclare `securitySchemes` et `security` dans l'OpenAPI ; ne refuse jamais lui-même (`auto_error=False`) :
# le jeton est vérifié par le gateway, les rôles par les gardes de ce module.
bearer = HTTPBearer(auto_error=False, description=(
    "Jeton JWT RS256. Il est vérifié par le gateway (auth_request vers le service auth) ; le service ne lit que "
    "X-User-Id et X-User-Role posés par le gateway et applique lui-même ses règles de rôle."
))

router = APIRouter(prefix="/v1/dashboard", tags=["dashboard"], responses=auth_errors, dependencies=[Depends(bearer)])
unavailable: dict[int | str, dict[str, Any]] = {
    503: {"description": "Source indisponible", "model": DashboardError},
}
invalid_query: dict[int | str, dict[str, Any]] = {
    422: {"description": "Paramètres invalides", "model": DashboardError},
}
stream_errors = {
    status: {
        "description": response["description"],
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/DashboardError"}}},
    }
    for status, response in (auth_errors | invalid_query).items()
}


def _dashboard(request: Request) -> Dashboard:
    return cast(Dashboard, request.app.state.dashboard)


DashboardDep = Annotated[Dashboard, Depends(_dashboard)]


@router.get("/overview", dependencies=[Depends(_require(OVERVIEW_READERS))], responses=unavailable)
async def overview(dashboard: DashboardDep) -> Overview:
    return await dashboard.overview()


@router.get("/orders", dependencies=[internal], responses={**unavailable, **invalid_query})
async def orders(
    dashboard: DashboardDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 50,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
) -> Page[OrderItem]:
    return await dashboard.orders(limit, offset)


@router.get("/hubs", dependencies=[internal], responses=unavailable)
async def hubs(dashboard: DashboardDep) -> Hubs:
    return await dashboard.hubs()


@router.get("/shipments/delays", dependencies=[internal], responses=unavailable)
async def delays(dashboard: DashboardDep) -> Delays:
    return await dashboard.delays()


@router.get("/stock", dependencies=[internal], responses=unavailable)
async def stock(dashboard: DashboardDep) -> Page[StockItem]:
    return await dashboard.stock()


@router.get("/services", dependencies=[internal])
async def services(dashboard: DashboardDep) -> Services:
    return await dashboard.services()


@router.get("/metrics", dependencies=[internal], responses=invalid_query)
async def metrics(
    dashboard: DashboardDep,
    window: Annotated[MetricWindow, Query(description="Fenêtre des courbes et des pics")] = "30m",
) -> Metrics:
    """Indicateurs de performance lus dans Prometheus ; `available` est faux sans le profil d'observabilité."""
    return await dashboard.metrics(window)


@router.get("/access", dependencies=[Depends(_require(ADMINS))])
async def access() -> Access:
    return access_matrix()


@router.get(
    "/stream", dependencies=[internal], response_class=EventSourceResponse, responses=stream_errors,
    response_description=(
        "Trames SSE avec data_age_seconds, stale_after_seconds, hubs, delays, stream et alerts. "
        "Le flux se ferme après la durée maximale configurée."
    ),
)
async def stream(
    dashboard: DashboardDep,
    once: Annotated[bool, Query(description="Une seule trame si 1")] = False,
) -> AsyncIterator[StreamEvent]:
    loop = get_running_loop()
    deadline = loop.time() + dashboard.settings.dashboard_sse_max_seconds
    try:
        async with timeout_at(deadline):
            await dashboard.wait_for_initial_reads()
    except TimeoutError:
        return
    while loop.time() < deadline:
        yield dashboard.stream_event()
        if once:
            return
        remaining = deadline - loop.time()
        if remaining <= 0:
            return
        await sleep(min(dashboard.settings.dashboard_sse_interval_seconds, remaining))
