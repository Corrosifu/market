import os
from decimal import Decimal
from pathlib import Path

import pytest
from market_streaming.settings import Settings


def test_settings_are_read_from_environment(monkeypatch, tmp_path: Path):
    environment = {
        "KAFKA_BOOTSTRAP_SERVERS": "broker:9093",
        "POSTGRES_HOST": "database",
        "POSTGRES_PORT": "5433",
        "POSTGRES_DB": "testdb",
        "REALTIME_DB_PASSWORD": "fixture",
        "HUB_SATURATION_THRESHOLD": ".72",
        "HUB_WINDOW_MINUTES": "7",
        "HUB_WATERMARK_MINUTES": "13",
        "HUB_MAX_FUTURE_MINUTES": "42",
        "CHECKPOINT_DIR": str(tmp_path),
        "STREAM_MAX_OFFSETS_PER_TRIGGER": "250",
    }
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    settings = Settings.from_environment()
    assert settings.kafka_bootstrap_servers == "broker:9093"
    assert settings.postgres_host == "database"
    assert settings.postgres_port == 5433
    assert settings.postgres_db == "testdb"
    assert settings.realtime_db_password == environment["REALTIME_DB_PASSWORD"]
    assert "REALTIME_DB_PASSWORD" not in os.environ
    assert settings.saturation_threshold == Decimal(".72")
    assert settings.window_minutes == 7
    assert settings.watermark_minutes == 13
    assert settings.max_future_minutes == 42
    assert settings.checkpoint_dir == str(tmp_path)
    assert settings.max_offsets_per_trigger == 250


def test_settings_reject_empty_realtime_password(monkeypatch):
    monkeypatch.setenv("REALTIME_DB_PASSWORD", "")

    with pytest.raises(ValueError, match="REALTIME_DB_PASSWORD"):
        Settings.from_environment()
