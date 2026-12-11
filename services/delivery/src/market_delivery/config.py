from market_common import BaseServiceSettings
from pydantic import Field, SecretStr
from pydantic_settings import SettingsConfigDict
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

DEFAULT_SHIPMENT_DELAY_MINUTES = 120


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

    def database_url(self) -> URL:
        return URL.create("postgresql+asyncpg", username="delivery_svc",
                          password=self.delivery_db_password.get_secret_value(), host=self.postgres_host,
                          port=self.postgres_port, database=self.postgres_db)


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(settings.database_url(), pool_pre_ping=True, hide_parameters=True)
