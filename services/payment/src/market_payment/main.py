from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from market_common import configure_logging, configure_uvicorn_logging, health_router
from market_common.telemetry import configure_telemetry, instrument_engine

from market_payment.adapters.postgres import PostgresPayments
from market_payment.api.routes import router
from market_payment.config import ServiceSettings, Settings, create_engine


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings.model_validate({})
    engine = create_engine(settings)
    instrument_engine(engine, tracer_provider=app.state.market_telemetry_provider)
    try:
        app.state.payments = PostgresPayments(engine)
        app.state.environment = settings.environment
        yield
    finally:
        await engine.dispose()


def create_app() -> FastAPI:
    settings = ServiceSettings()
    configure_logging(settings.service_name, settings.log_level)
    configure_uvicorn_logging()
    app = FastAPI(title="Market Payment", version="1.0.0", lifespan=lifespan)
    configure_telemetry(app, settings.service_name)

    async def ready() -> bool:
        return await app.state.payments.ready() is True

    app.include_router(health_router({"postgres": ready}))
    app.include_router(router)
    return app
