from typing import Self

from market_common import BaseServiceSettings
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import SettingsConfigDict
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

DEFAULT_SHIPMENT_DELAY_MINUTES = 120
DEFAULT_PROMISE_P50_HOURS = 73
DEFAULT_PROMISE_P90_HOURS = 148
DEFAULT_PROMISE_BASIS_N = 1262
DEFAULT_PROMISE_BASIS_LABEL = "1 262 colis livrés synthétiques du jeu de démonstration"


class ServiceSettings(BaseServiceSettings):
    service_name: str = "delivery"


class Settings(ServiceSettings):
    model_config = SettingsConfigDict(hide_input_in_errors=True)
    postgres_host: str = "postgres"
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    postgres_db: str = "market"
    delivery_db_password: SecretStr = Field(validation_alias="DELIVERY_DB_PASSWORD")
    kafka_bootstrap_servers: str = "kafka:9092"

    shipment_delay_minutes: int = Field(default=DEFAULT_SHIPMENT_DELAY_MINUTES, ge=1,
                                        validation_alias="SHIPMENT_DELAY_MINUTES")
    promise_p50_hours: int = Field(default=DEFAULT_PROMISE_P50_HOURS, ge=1)
    promise_p90_hours: int = Field(default=DEFAULT_PROMISE_P90_HOURS, ge=1)
    promise_basis_n: int = Field(default=DEFAULT_PROMISE_BASIS_N, gt=0)
    promise_basis_label: str = DEFAULT_PROMISE_BASIS_LABEL
    # Hypothèse : un hub saturé (alerte à 90 %) rouvre quand son occupation repasse sous 80 % de sa capacité.
    hub_reopen_ratio: float = Field(default=0.80, gt=0, lt=1, validation_alias="HUB_REOPEN_RATIO")

    @field_validator("promise_basis_label")
    @classmethod
    def check_promise_basis_label(cls, value: str) -> str:
        if "synthétique" not in value.casefold():
            raise ValueError("PROMISE_BASIS_LABEL doit contenir « synthétique »")
        return value

    @model_validator(mode="after")
    def check_promise_hours(self) -> Self:
        if self.promise_p90_hours < self.promise_p50_hours:
            raise ValueError("PROMISE_P90_HOURS doit être supérieur ou égal à PROMISE_P50_HOURS")
        return self

    def database_url(self) -> URL:
        return URL.create("postgresql+asyncpg", username="delivery_svc",
                          password=self.delivery_db_password.get_secret_value(), host=self.postgres_host,
                          port=self.postgres_port, database=self.postgres_db)


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(settings.database_url(), pool_pre_ping=True, hide_parameters=True)
