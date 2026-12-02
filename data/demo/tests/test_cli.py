import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest

from data.demo.__main__ import main
from data.demo.fetch import DownloadUnavailable, IntegrityError


def test_up_demo_falls_back_only_when_download_is_unavailable(monkeypatch, capsys):
    def unavailable(*args):
        raise DownloadUnavailable("Réseau indisponible")

    monkeypatch.setattr("data.demo.__main__.prepared_dataset", unavailable)
    monkeypatch.setattr("sys.argv", ["data.demo", "up-demo"])
    assert main() == 0
    assert "fixtures locales" in capsys.readouterr().err


@pytest.mark.parametrize("action", ["fetch", "load", "up-demo", "replay"])
def test_integrity_errors_remain_failures_in_all_commands(monkeypatch, action):
    def corrupt(*args):
        raise IntegrityError("SHA-256 incorrect")

    monkeypatch.setattr("data.demo.__main__.prepared_dataset", corrupt)
    monkeypatch.setattr("sys.argv", ["data.demo", action])
    assert main() == 1


@pytest.mark.parametrize("code", [0, 2])
def test_replay_uses_verified_tables_read_only_and_preserves_exit_code(monkeypatch, tmp_path, capsys, code):
    package = tmp_path / "dataset with spaces"
    tables = package / "tables"
    tables.mkdir(parents=True)
    (tables / "event_deliveries.csv").touch()
    calls = []

    @contextmanager
    def verified(*args):
        calls.append("verified")
        try:
            yield package
        finally:
            calls.append("released")

    def run(args, **kwargs):
        calls.append(args)
        assert kwargs.get("shell") is not True
        assert kwargs["cwd"] == Path(__file__).resolve().parents[3]
        return subprocess.CompletedProcess(args, code)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("data.demo.__main__.prepared_dataset", verified)
    monkeypatch.setattr("data.demo.__main__.subprocess.run", run)
    monkeypatch.setattr("sys.argv", ["data.demo", "replay", "--speed", "20000", "--duplicate-rate", "0.1",
                                    "--max-delay-seconds", "0.2", "--shuffle", "--seed", "42"])
    assert main() == code
    if code:
        assert f"code {code}" in capsys.readouterr().err
    assert calls == ["verified", [
        "docker", "compose", "run", "--rm", "-v", f"{tables}:/data:ro", "simulator",
        "--replay", "/data/event_deliveries.csv", "--speed", "20000", "--duplicate-rate", "0.1",
        "--max-delay-seconds", "0.2", "--seed", "42", "--shuffle",
    ], "released"]
