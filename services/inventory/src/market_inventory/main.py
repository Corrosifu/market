import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from market_common import JsonFormatter, configure_logging, configure_uvicorn_logging, health_router
from market_common.telemetry import configure_telemetry, instrument_engine

from market_inventory.adapters.postgres import PostgresInventory
from market_inventory.api.routes import router
from market_inventory.config import ServiceSettings, Settings, create_engine


class InventoryJsonFormatter(JsonFormatter):
    def format(self, record: logging.LogRecord) -> str:
        message = super().format(record)
        if "stock_update" not in record.__dict__:
            return message
        event = json.loads(message)
        event["stock_update"] = record.__dict__["stock_update"]
        return json.dumps(event, ensure_ascii=False)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings.model_validate({})
    engine = create_engine(settings)
    instrument_engine(engine, tracer_provider=app.state.market_telemetry_provider)
    try:
        app.state.inventory = PostgresInventory(engine)
        yield
    finally:
        await engine.dispose()


def create_app() -> FastAPI:
    settings = ServiceSettings()
    configure_logging(settings.service_name, settings.log_level)
    for handler in logging.getLogger().handlers:
        if isinstance(handler.formatter, JsonFormatter):
            handler.setFormatter(InventoryJsonFormatter(settings.service_name))
    configure_uvicorn_logging()
    app = FastAPI(title="Market Inventory", version="1.0.0", lifespan=lifespan)
    configure_telemetry(app, settings.service_name)

    async def ready() -> bool:
        return await app.state.inventory.ready() is True

    app.include_router(health_router({"postgres": ready}))
    app.include_router(router)
    return app
