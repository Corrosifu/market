import os
from dataclasses import dataclass, field
from decimal import Decimal

import psycopg
from psycopg.rows import TupleRow


@dataclass(frozen=True)
class Settings:
    kafka_bootstrap_servers: str
    postgres_host: str
    postgres_port: int
    postgres_db: str
    realtime_db_password: str = field(repr=False)
    saturation_threshold: Decimal
    window_minutes: int
    watermark_minutes: int
    max_future_minutes: int
    checkpoint_dir: str
    max_offsets_per_trigger: int

    @classmethod
    def from_environment(cls) -> "Settings":
        env = os.environ
        password = env.pop("REALTIME_DB_PASSWORD")
        if not password:
            raise ValueError("REALTIME_DB_PASSWORD ne peut pas être vide")
        settings = cls(
            kafka_bootstrap_servers=env.get("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092"),
            postgres_host=env.get("POSTGRES_HOST", "postgres"),
            postgres_port=int(env.get("POSTGRES_PORT", "5432")),
            postgres_db=env.get("POSTGRES_DB", "market"),
            realtime_db_password=password,
            saturation_threshold=Decimal(env["HUB_SATURATION_THRESHOLD"]),
            window_minutes=int(env["HUB_WINDOW_MINUTES"]),
            watermark_minutes=int(env["HUB_WATERMARK_MINUTES"]),
            max_future_minutes=int(env["HUB_MAX_FUTURE_MINUTES"]),
            checkpoint_dir=env.get("CHECKPOINT_DIR", "/checkpoints/hub-presence"),
            max_offsets_per_trigger=int(env.get("STREAM_MAX_OFFSETS_PER_TRIGGER", "10000")),
        )
        if not settings.saturation_threshold.is_finite() or not 0 <= settings.saturation_threshold <= 1:
            raise ValueError("HUB_SATURATION_THRESHOLD doit être compris entre 0 et 1")
        if min(settings.window_minutes, settings.watermark_minutes, settings.max_offsets_per_trigger) <= 0:
            raise ValueError("Les durées et STREAM_MAX_OFFSETS_PER_TRIGGER doivent être strictement positifs")
        if settings.max_future_minutes < 0:
            raise ValueError("HUB_MAX_FUTURE_MINUTES doit être positif ou nul")
        return settings

    def connect(self) -> psycopg.Connection[TupleRow]:
        return psycopg.connect(
            host=self.postgres_host,
            port=self.postgres_port,
            dbname=self.postgres_db,
            user="realtime_svc",
            password=self.realtime_db_password,
            connect_timeout=5,
        )
