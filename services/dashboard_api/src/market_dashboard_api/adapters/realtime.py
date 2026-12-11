import asyncio
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from market_common.telemetry import instrument_engine
from market_dashboard_api.adapters.http import SourceUnavailable
from opentelemetry.sdk.trace import TracerProvider
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import URL, TextClause, text
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


class ProgressSample(BaseModel):
    kafka_lag: int | None
    input_rows_per_second: float | None
    recorded_at: AwareDatetime


class HubWindow(BaseModel):
    hub_id: str
    occupied: int
    capacity: int
    saturated: bool
    window_end: AwareDatetime


class Realtime:
    def __init__(self, url: URL | None, *, tracer_provider: TracerProvider | None = None) -> None:
        self._engine: AsyncEngine | None = None
        if url is not None:
            self._engine = create_async_engine(url, pool_pre_ping=True, hide_parameters=True, pool_size=2,
                                               max_overflow=0, connect_args={"timeout": 1})
            if tracer_provider is not None:
                instrument_engine(self._engine, tracer_provider=tracer_provider)

    async def _read(self, query: TextClause, parameters: Mapping[str, Any] | None = None) -> Sequence[RowMapping]:
        if self._engine is None:
            return []
        try:
            async with asyncio.timeout(2), self._engine.connect() as connection:
                result = await connection.execute(query, parameters)
                return result.mappings().all()
        except (SQLAlchemyError, OSError, TimeoutError):
            raise SourceUnavailable("realtime") from None

    async def latest(self) -> ProgressSample | None:
        rows = await self._read(text("""
            SELECT kafka_lag, input_rows_per_second, recorded_at
            FROM realtime.stream_progress
            ORDER BY recorded_at DESC, batch_id DESC LIMIT 1
        """))
        return ProgressSample.model_validate(rows[0]) if rows else None

    async def latest_hubs(self, hub_ids: list[str]) -> dict[str, HubWindow]:
        if not hub_ids:
            return {}
        rows = await self._read(text("""
            SELECT DISTINCT ON (hub_id) hub_id, occupied, capacity, saturated, window_end
            FROM realtime.hub_occupancy_window
            WHERE hub_id = ANY(CAST(:hub_ids AS text[]))
            ORDER BY hub_id, window_end DESC, window_start DESC
        """), {"hub_ids": hub_ids})
        return {row["hub_id"]: HubWindow.model_validate(row) for row in rows}

    async def ready(self) -> bool:
        if self._engine is None:
            return False
        await self.latest()
        return True

    async def close(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()


def seconds_since(now: datetime, recorded_at: datetime) -> float:
    return max(0.0, (now - recorded_at).total_seconds())
