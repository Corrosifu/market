import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from market_common import configure_logging, configure_uvicorn_logging, health_router
from market_common.telemetry import configure_telemetry, instrument_engine

from market_delivery.adapters.consumer import AlertConsumer, EventConsumer
from market_delivery.adapters.postgres import PostgresDelivery
from market_delivery.api.routes import router
from market_delivery.application.service import Conflict, DeliveryService, NotFound
from market_delivery.config import ServiceSettings, Settings, create_engine


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings.model_validate({})
    engine = create_engine(settings)
    instrument_engine(engine, tracer_provider=app.state.market_telemetry_provider)
    repository = PostgresDelivery(engine, settings.hub_reopen_ratio)
    service = DeliveryService(
        repository,
        shipment_delay_minutes=settings.shipment_delay_minutes,
        promise_p50_hours=settings.promise_p50_hours,
        promise_p90_hours=settings.promise_p90_hours,
        promise_basis_n=settings.promise_basis_n,
        promise_basis_label=settings.promise_basis_label,
    )
    consumer = EventConsumer(service, settings.kafka_bootstrap_servers)
    alert_consumer = AlertConsumer(service, settings.kafka_bootstrap_servers)
    app.state.repository, app.state.service = repository, service
    app.state.consumer, app.state.alert_consumer = consumer, alert_consumer
    stop = asyncio.Event()
    tasks = [asyncio.create_task(consumer.run(stop)), asyncio.create_task(alert_consumer.run(stop))]
    try:
        yield
    finally:
        stop.set()
        try:
            await asyncio.gather(*tasks)
        finally:
            await engine.dispose()


def create_app() -> FastAPI:
    settings = ServiceSettings()
    configure_logging(settings.service_name, settings.log_level)
    configure_uvicorn_logging()
    app = FastAPI(title="Market Delivery", version="1.0.0", lifespan=lifespan)
    configure_telemetry(app, settings.service_name)

    @app.exception_handler(Conflict)
    async def conflict(request: Request, error: Conflict) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(NotFound)
    async def missing(request: Request, error: NotFound) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=404)

    async def ready() -> bool:
        return bool(await app.state.repository.ready())

    app.include_router(health_router({"postgres": ready}))
    app.include_router(router)
    return app


app = create_app()
