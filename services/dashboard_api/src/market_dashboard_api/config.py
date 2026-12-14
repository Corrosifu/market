from market_common import BaseServiceSettings
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import SettingsConfigDict
from sqlalchemy import URL


class ServiceSettings(BaseServiceSettings):
    service_name: str = "dashboard_api"


class Settings(ServiceSettings):
    model_config = SettingsConfigDict(hide_input_in_errors=True, allow_inf_nan=False)

    pseudonymization_key: SecretStr
    order_url: str = "http://order:8000"
    delivery_url: str = "http://delivery:8000"
    inventory_url: str = "http://inventory:8000"
    catalog_url: str = "http://catalog:8000"
    auth_url: str = "http://auth:8000"

    postgres_host: str = "postgres"
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    postgres_db: str = "market"
    dashboard_db_password: SecretStr = SecretStr("")

    hub_saturation_threshold: float = Field(default=0.85, gt=0, le=1)
    hub_window_minutes: int = Field(default=5, gt=0)
    hub_watermark_minutes: int = Field(default=10, ge=0)
    shipment_delay_minutes: int = Field(default=120, ge=1)
    stock_tension_threshold: int = Field(default=15, ge=0)
    stock_critical_threshold: int = Field(default=5, ge=0)
    payment_failure_alert_percent: float = Field(default=10, ge=0, le=100)
    order_spike_factor: float = Field(default=2, gt=1)
    dashboard_poll_seconds: float = Field(default=5, gt=0)
    dashboard_inventory_poll_seconds: float = Field(default=5, gt=0)
    dashboard_services_cache_seconds: float = Field(default=3, gt=0)
    dashboard_sse_interval_seconds: float = Field(default=1, gt=0)
    dashboard_sse_max_seconds: float = Field(default=600, gt=0)
    dashboard_stale_after_seconds: float = Field(default=15, gt=0)
    dashboard_metrics_cache_seconds: float = Field(default=5, gt=0)

    # Indicateurs de performance lus dans Prometheus (profil `obs`). Objectifs : hypothèses de démonstration.
    prometheus_url: str = "http://prometheus:9090"
    observability_latency_objective_ms: float = Field(default=1000, gt=0)
    observability_error_objective_percent: float = Field(default=1, ge=0, le=100)
    observability_kafka_lag_objective: int = Field(default=1000, ge=0)

    @property
    def hub_live_stale_after_seconds(self) -> int:
        return (self.hub_window_minutes + self.hub_watermark_minutes) * 60

    @field_validator("pseudonymization_key")
    @classmethod
    def require_key(cls, key: SecretStr) -> SecretStr:
        value = key.get_secret_value()
        if len(value) < 32 or value.startswith("change-me"):
            raise ValueError("PSEUDONYMIZATION_KEY doit contenir au moins 32 caractères et éviter le préfixe change-me")
        return key

    def database_url(self) -> URL | None:
        password = self.dashboard_db_password.get_secret_value()
        if not password:
            return None
        return URL.create("postgresql+asyncpg", username="dashboard_svc", password=password,
                          host=self.postgres_host, port=self.postgres_port, database=self.postgres_db)
