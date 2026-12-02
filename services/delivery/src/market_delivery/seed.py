"""Fixtures locales ; ne lit aucun fichier de secrets."""
import asyncio
import os

from market_delivery.adapters.postgres import PostgresDelivery
from market_delivery.config import Settings, create_engine


async def seed() -> None:
    if os.environ.get("ENVIRONMENT", "local") != "local":
        raise RuntimeError("Seed refusé hors ENVIRONMENT=local")
    engine = create_engine(Settings.model_validate({}))
    try:
        await PostgresDelivery(engine).seed()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
