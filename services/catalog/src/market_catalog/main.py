"""Assemblage du service catalogue : `uvicorn --factory market_catalog.main:create_app`."""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from market_common import configure_logging, configure_uvicorn_logging, health_router
from market_common.telemetry import configure_telemetry
from pymongo.monitoring import CommandListener

from market_catalog.adapters.inventory import InventoryClient
from market_catalog.adapters.mongo import open_catalog
from market_catalog.api import rest
from market_catalog.api.graphql import graphql_router
from market_catalog.application.fixtures import load_fixtures_if_empty
from market_catalog.domain.model import (
    CatalogError,
    InvalidRequest,
    NotASeller,
    ProductConflict,
    ProductCreationFailed,
    ProductManagementUnavailable,
    ProductRejected,
    Unauthenticated,
    UnknownCategory,
    UnknownProduct,
    UnknownSeller,
)
from market_catalog.settings import CatalogSettings

logger = logging.getLogger(__name__)

STATUS_OF: dict[type[CatalogError], int] = {
    InvalidRequest: 422,
    UnknownCategory: 422,
    ProductRejected: 422,
    NotASeller: 403,
    UnknownSeller: 403,
    Unauthenticated: 401,
    UnknownProduct: 404,
    ProductConflict: 409,
    ProductCreationFailed: 503,
    ProductManagementUnavailable: 503,
}


async def _catalog_error(_: Request, exc: Exception) -> JSONResponse:
    code = next((c for kind, c in STATUS_OF.items() if isinstance(exc, kind)), 400)
    return JSONResponse(status_code=code, content={"detail": str(exc)})


def create_app(settings: CatalogSettings | None = None, *,
               event_listeners: Sequence[CommandListener] = ()) -> FastAPI:
    """`event_listeners` : écouteurs de commandes pymongo (les tests comptent ainsi les requêtes réelles)."""
    settings = settings or CatalogSettings()  # type: ignore[call-arg]  # MONGO_URL lu de l'environnement
    configure_logging(settings.service_name, settings.log_level)
    configure_uvicorn_logging()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with open_catalog(settings.mongo_url.get_secret_value(), event_listeners=event_listeners) as opened:
            catalog, schemas = opened
            await load_fixtures_if_empty(catalog, environment=settings.environment)
            app.state.catalog = catalog
            app.state.category_schemas = schemas
            yield

    app = FastAPI(title="Market catalog", version="0.1.0", lifespan=lifespan)
    configure_telemetry(app, settings.service_name)
    app.state.inventory = InventoryClient(settings.inventory_url)
    app.state.low_stock_threshold = settings.low_stock_threshold
    app.add_exception_handler(CatalogError, _catalog_error)

    async def mongo_ready() -> bool:
        return bool(await app.state.catalog.ping())

    app.include_router(health_router({"mongo": mongo_ready}))
    app.include_router(rest.router)
    app.include_router(graphql_router())
    _declare_optional_graphql_security(app)
    return app


def _declare_optional_graphql_security(app: FastAPI) -> None:
    """Les requêtes GraphQL restent publiques, les mutations exigent un rôle : la sécurité y est facultative.

    `{}` signifie « sans jeton » dans l'OpenAPI. Le schéma `HTTPBearer` est déjà déclaré par les routes REST protégées.
    """
    default_openapi = app.openapi

    def openapi_with_graphql_security() -> dict[str, Any]:
        schema = default_openapi()
        schema["paths"]["/v1/catalog/graphql"]["post"]["security"] = [{}, {"HTTPBearer": []}]
        return schema

    app.openapi = openapi_with_graphql_security  # type: ignore[method-assign]
