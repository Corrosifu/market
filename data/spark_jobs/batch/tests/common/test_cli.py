import sys
from pathlib import Path
from types import ModuleType

import pytest
from market_batch.__main__ import main
from market_batch.common.settings import Settings


def test_main_runs_requested_stage_with_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Settings] = []
    module = ModuleType("market_batch.raw")
    module.run = calls.append
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", "test-broker:9092")

    main(["raw"])

    assert len(calls) == 1
    assert calls[0].kafka_bootstrap_servers == "test-broker:9092"


def test_main_reports_missing_stage(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setitem(sys.modules, "market_batch.catalog", None)

    main(["catalog"])

    assert "catalog" in capsys.readouterr().err


def test_main_propagates_missing_dependency_in_existing_stage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / "catalog.py").write_text("import missing_catalog_dependency\n", encoding="utf-8")
    monkeypatch.delitem(sys.modules, "market_batch.catalog", raising=False)
    monkeypatch.setattr(sys.modules["market_batch"], "__path__", [str(tmp_path)])

    with pytest.raises(ModuleNotFoundError, match="missing_catalog_dependency"):
        main(["catalog"])
