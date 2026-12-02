"""Restaure le stock des essais locaux et du catalogue de démonstration, réservations comprises."""

import asyncio
import os

from market_inventory.adapters.postgres import PostgresInventory
from market_inventory.config import Settings, create_engine


async def seed() -> None:
    if os.environ.get("ENVIRONMENT", "local") != "local":
        raise RuntimeError("Seed refusé hors ENVIRONMENT=local")
    settings = Settings.model_validate({})
    engine = create_engine(settings)
    try:
        await PostgresInventory(engine).seed()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
