import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from market_common import configure_logging, configure_uvicorn_logging, get_trace_id, health_router
from market_common.telemetry import configure_telemetry

from market_dashboard_api.adapters.http import RequestHttp, SourceUnavailable
from market_dashboard_api.adapters.http import request_http as default_transport
from market_dashboard_api.adapters.realtime import Realtime
from market_dashboard_api.api.routes import router
from market_dashboard_api.application.dashboard import Dashboard
from market_dashboard_api.config import ServiceSettings, Settings
from market_dashboard_api.models import DashboardError

logger = logging.getLogger(__name__)


def _error(status: int, code: str, message: str, headers: Mapping[str, str] | None = None) -> JSONResponse:
    body = DashboardError(code=code, message=message, trace_id=get_trace_id())
    return JSONResponse(body.model_dump(), status_code=status, headers=headers)


def create_app(settings: Settings | None = None, *, request_http: RequestHttp = default_transport,
               clock: Callable[[], float] = time.monotonic) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        config = settings or Settings.model_validate({})
        realtime = Realtime(config.database_url(), tracer_provider=provider)
        try:
            app.state.realtime = realtime
            dashboard = Dashboard(config, request_http, realtime, clock)
            app.state.dashboard = dashboard
            polling = asyncio.create_task(dashboard.poll())
            try:
                yield
            finally:
                polling.cancel()
                with suppress(asyncio.CancelledError):
                    await polling
        finally:
            await realtime.close()

    logging_settings = settings or ServiceSettings()
    configure_logging(logging_settings.service_name, logging_settings.log_level)
    configure_uvicorn_logging()
    app = FastAPI(title="Market Dashboard API", version="1.0.0", lifespan=lifespan)
    provider = configure_telemetry(app, logging_settings.service_name)
    app.openapi_version = "3.2.0"  # itemSchema décrit le contenu des trames SSE.

    @app.exception_handler(SourceUnavailable)
    async def unavailable(_: Request, error: SourceUnavailable) -> JSONResponse:
        logger.warning("source du dashboard indisponible : %s", error)
        return _error(503, "SOURCE_UNAVAILABLE", "Source indisponible")

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, error: HTTPException) -> JSONResponse:
        code = {401: "UNAUTHENTICATED", 403: "FORBIDDEN"}.get(error.status_code, "HTTP_ERROR")
        return _error(error.status_code, code, str(error.detail), error.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, error: RequestValidationError) -> JSONResponse:
        return _error(422, "INVALID_REQUEST", "Paramètres invalides")

    async def ready() -> bool:
        realtime: Realtime = app.state.realtime
        return await realtime.ready()

    app.include_router(health_router({"realtime": ready}))
    app.include_router(router)
    return app


app = create_app()
