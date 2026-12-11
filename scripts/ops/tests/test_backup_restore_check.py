import json
import subprocess

import pytest

from scripts.ops import backup_restore_check
from scripts.ops.backup_restore_check import compare_counts, write_report


@pytest.fixture
def simulated_compose(monkeypatch, tmp_path):
    actions = []
    responses = {}

    def run(command, *, stdin=None, stdout=None):
        tool = command[5]
        action = command[-1] if tool in {"psql", "mongosh"} else tool
        actions.append(action)
        for fragment, response in responses.items():
            if fragment in action:
                if isinstance(response, Exception):
                    raise response
                return response
        if stdout is not None:
            stdout.write(b"archive")
        if "SELECT NOT EXISTS" in action:
            return "t"
        if "getDBNames()" in action:
            return "false"
        if "count(*)" in action:
            return "2|3|2|1"
        if "countDocuments" in action:
            return "2"
        return ""

    monkeypatch.setattr(backup_restore_check, "ROOT", tmp_path)
    monkeypatch.setattr(backup_restore_check, "run", run)
    return actions, responses


def test_failed_mongo_restore_cleans_both_targets_and_exits_nonzero(simulated_compose, capsys, tmp_path):
    actions, responses = simulated_compose
    responses["mongorestore"] = RuntimeError("archive MongoDB illisible")

    assert backup_restore_check.main() != 0

    assert "archive MongoDB illisible" in capsys.readouterr().err
    assert actions.index("CREATE DATABASE market_restore_check TEMPLATE template0") < actions.index("pg_restore")
    assert actions.index("pg_restore") < actions.index("mongorestore")
    assert "getSiblingDB('market_restore_check_mongo').dropDatabase()" in actions[-2]
    assert actions[-1] == "DROP DATABASE market_restore_check"
    assert not (tmp_path / "artifacts/backups/restore-report.json").exists()


def test_failed_postgres_create_leaves_existing_target_untouched(simulated_compose, capsys):
    actions, responses = simulated_compose
    create = "CREATE DATABASE market_restore_check TEMPLATE template0"
    responses[create] = RuntimeError("database already exists")

    assert backup_restore_check.main() != 0

    assert "database already exists" in capsys.readouterr().err
    assert actions == [create]


def test_existing_mongo_target_is_neither_restored_over_nor_dropped(simulated_compose, capsys):
    actions, responses = simulated_compose
    responses["getDBNames()"] = "true"

    assert backup_restore_check.main() != 0

    assert "market_restore_check_mongo existe déjà" in capsys.readouterr().err
    assert "mongorestore" not in actions
    assert all("dropDatabase" not in action for action in actions)
    assert actions[-1] == "DROP DATABASE market_restore_check"


@pytest.mark.parametrize(
    ("query", "response", "empty_collection"),
    [
        ("count(*)", "2|0|2|1", "orders.order_lines"),
        ("countDocuments", "0", "products"),
    ],
)
def test_empty_source_rejects_verification(simulated_compose, capsys, tmp_path, query, response, empty_collection):
    actions, responses = simulated_compose
    responses[query] = response

    assert backup_restore_check.main() != 0

    output = capsys.readouterr()
    assert "Source vide" in output.err
    assert empty_collection in output.err
    assert "Restauration vérifiée" not in output.out
    assert "pg_dump" not in actions
    assert "mongodump" not in actions
    assert not (tmp_path / "artifacts/backups/restore-report.json").exists()


def test_subprocess_timeout_reports_manual_recovery(monkeypatch, tmp_path, capsys):
    def run(command, *, timeout, **kwargs):
        assert 0 < timeout <= 600
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(backup_restore_check, "ROOT", tmp_path)
    monkeypatch.setattr(subprocess, "run", run)

    assert backup_restore_check.main() != 0

    error = capsys.readouterr().err
    assert "postgres/psql a dépassé le délai" in error
    assert "supprimez manuellement les cibles" in error
    assert "market_restore_check (PostgreSQL)" in error
    assert "market_restore_check_mongo (MongoDB)" in error


@pytest.mark.parametrize(
    ("service", "tool", "first_line"),
    [
        ("postgres", "pg_restore", b"error: " + b"x" * 160 + b"hidden_value"),
        ("postgres", "psql", b"error: relation missing"),
        ("mongo", "mongorestore", b"error: invalid document"),
    ],
)
def test_command_error_keeps_only_a_bounded_first_line(monkeypatch, service, tool, first_line):
    command = backup_restore_check.compose_command(service, tool)
    result = subprocess.CompletedProcess(command, 1, stderr=first_line + b"\r\nprivate_data")
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: result)

    with pytest.raises(RuntimeError, match=rf"{service}/{tool} .*code 1") as error:
        backup_restore_check.run(command)

    assert str(error.value).endswith(first_line[:160].decode())


def test_compare_counts_rejects_a_difference_in_any_table():
    with pytest.raises(ValueError, match=r"orders.order_lines.*source=3.*restauré=2"):
        compare_counts({"orders.orders": 1, "orders.order_lines": 3}, {"orders.orders": 1, "orders.order_lines": 2})


def test_write_report_keeps_the_contract_and_repository_relative_paths(tmp_path):
    backups = tmp_path / "artifacts" / "backups"
    archives = backups / "run"
    archives.mkdir(parents=True)
    tables = compare_counts({"orders.orders": 0, "inventory.stock": 3}, {"inventory.stock": 3, "orders.orders": 0})

    write_report(tmp_path, archives / "postgres.dump", archives / "mongo.archive", tables, {"source": 2, "restored": 2})

    assert json.loads((backups / "restore-report.json").read_text(encoding="utf-8")) == {
        "postgres": {
            "target_empty_before": True,
            "dump_path": "artifacts/backups/run/postgres.dump",
            "tables": {
                "orders.orders": {"source": 0, "restored": 0},
                "inventory.stock": {"source": 3, "restored": 3},
            },
        },
        "mongo": {
            "target_empty_before": True,
            "dump_path": "artifacts/backups/run/mongo.archive",
            "source_database": "market",
            "products": {"source": 2, "restored": 2},
        },
    }
