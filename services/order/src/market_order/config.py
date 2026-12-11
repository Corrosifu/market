from decimal import Decimal
from typing import Self

from market_common import BaseServiceSettings
from pydantic import AnyHttpUrl, BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import SettingsConfigDict
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


class SummarySettings(BaseModel):
    order_summary_sales_window_hours: int = Field(default=6, ge=1)
    order_summary_payment_window_hours: int = Field(default=1, ge=1)
    order_summary_payment_min_orders: int = Field(default=5, ge=1)
    order_summary_hourly_window_hours: int = Field(default=12, ge=1)


class ServiceSettings(BaseServiceSettings):
    service_name: str = "order"
    # Les commandes du jeu de démonstration sont synthétiques ; à passer à false avec des ventes réelles.
    order_data_is_synthetic: bool = True


class Settings(ServiceSettings, SummarySettings):
    model_config = SettingsConfigDict(hide_input_in_errors=True)
    environment: str = "local"
    postgres_host: str = "postgres"
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    postgres_db: str = "market"
    orders_db_password: SecretStr = Field(validation_alias="ORDERS_DB_PASSWORD")
    inventory_url: str = "http://inventory:8000"
    catalog_url: AnyHttpUrl = AnyHttpUrl("http://catalog:8000")
    catalog_timeout_seconds: float = Field(default=1, gt=0, allow_inf_nan=False)
    payment_url: str = "http://payment:8000"
    delivery_url: str = ""
    delivery_timeout_seconds: float = Field(default=1, gt=0, allow_inf_nan=False)
    kafka_bootstrap_servers: str = "kafka:9092"
    payment_timeout_seconds: float = Field(default=1, gt=0, allow_inf_nan=False)
    inventory_timeout_seconds: float = Field(default=1, gt=0, allow_inf_nan=False)
    retry_attempts: int = Field(default=3, ge=1)
    retry_backoff_seconds: float = Field(default=0.1, ge=0, le=0.2, allow_inf_nan=False)
    breaker_failure_threshold: int = Field(default=3, ge=1)
    breaker_reset_seconds: float = Field(default=5, gt=0, allow_inf_nan=False)
    bulkhead_max_concurrent: int = Field(default=20, ge=1)
    saga_stuck_seconds: float = Field(default=60, gt=0, allow_inf_nan=False)
    saga_recovery_interval_seconds: float = Field(default=10, gt=0, allow_inf_nan=False)
    order_stub_unit_price_gbp: Decimal = Field(default=Decimal("10.00"), gt=0, max_digits=12, decimal_places=2)
    outbox_poll_seconds: float = Field(default=1, gt=0, allow_inf_nan=False)
    kafka_delivery_timeout_seconds: float = Field(default=5, gt=0, allow_inf_nan=False)

    @field_validator("delivery_url")
    @classmethod
    def normalize_delivery_url(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def validate_resilience(self) -> Self:
        if self.breaker_failure_threshold > self.retry_attempts:
            raise ValueError("BREAKER_FAILURE_THRESHOLD doit être <= RETRY_ATTEMPTS")
        if not self.delivery_url and self.environment != "local":
            raise ValueError("DELIVERY_URL est obligatoire hors ENVIRONMENT=local")
        return self

    def database_url(self) -> URL:
        return URL.create(
            "postgresql+asyncpg",
            username="orders_svc",
            password=self.orders_db_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(settings.database_url(), pool_pre_ping=True, hide_parameters=True)
