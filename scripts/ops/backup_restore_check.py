"""Vérifie les sauvegardes logiques de la pile Compose Market."""

import json
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from tempfile import mkdtemp
from typing import BinaryIO

ROOT = Path(__file__).resolve().parents[2]
BACKUPS = Path("artifacts/backups")
SOURCE = "market"
POSTGRES_TARGET = "market_restore_check"
MONGO_TARGET = "market_restore_check_mongo"
TABLES = ("orders.orders", "orders.order_lines", "inventory.stock", "delivery.shipments")
COMMAND_TIMEOUT_SECONDS = 300
STDERR_MAX_CHARS = 160

POSTGRES_EMPTY = """
SELECT NOT EXISTS (
    SELECT FROM pg_namespace
    WHERE nspname NOT IN ('information_schema', 'public') AND nspname !~ '^pg_'
) AND NOT EXISTS (
    SELECT FROM pg_class WHERE relnamespace = 'public'::regnamespace
)
"""


def compose_command(service: str, *args: str) -> list[str]:
    return ["docker", "compose", "exec", "-T", service, *args]


def archive_commands() -> dict[str, tuple[list[str], list[str]]]:
    return {
        "postgres": (
            compose_command("postgres", "pg_dump", "-Fc", "-U", "postgres", "-d", SOURCE),
            compose_command(
                "postgres", "pg_restore", "-U", "postgres", "-d", POSTGRES_TARGET,
                "--no-owner", "--no-privileges", "--exit-on-error",
            ),
        ),
        "mongo": (
            compose_command("mongo", "mongodump", "--archive", "--db", SOURCE),
            compose_command(
                "mongo", "mongorestore", "--archive", "--stopOnError",
                f"--nsFrom={SOURCE}.*", f"--nsTo={MONGO_TARGET}.*",
            ),
        ),
    }


def run(
    command: list[str], *, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None
) -> str:
    try:
        result = subprocess.run(
            command, cwd=ROOT, stdin=stdin if stdin is not None else subprocess.DEVNULL,
            stdout=stdout if stdout is not None else subprocess.PIPE, stderr=subprocess.PIPE, check=False,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"{command[4]}/{command[5]} a dépassé le délai de {error.timeout} s") from None
    if result.returncode:
        lines = result.stderr.decode("utf-8", errors="replace").splitlines()
        detail = lines[0].strip()[:STDERR_MAX_CHARS] if lines else ""
        raise RuntimeError(f"{command[4]}/{command[5]} a échoué (code {result.returncode}) : {detail}")
    return result.stdout.decode("utf-8").strip() if result.stdout else ""


def postgres_query(database: str, query: str) -> str:
    return run(compose_command(
        "postgres", "psql", "-X", "-U", "postgres", "-d", database,
        "-v", "ON_ERROR_STOP=1", "-tA", "-c", query,
    ))


def mongo_query(query: str) -> str:
    return run(compose_command("mongo", "mongosh", "--quiet", "--eval", query))


def postgres_counts(database: str) -> dict[str, int]:
    counts = ", ".join(f"(SELECT count(*) FROM {table})" for table in TABLES)  # noqa: S608 - noms constants
    result = postgres_query(database, f"SELECT {counts}")
    return dict(zip(TABLES, map(int, result.split("|")), strict=True))


def mongo_count(database: str) -> int:
    return int(mongo_query(f"db.getSiblingDB('{database}').products.countDocuments({{}})"))


def compare_counts(source: dict[str, int], restored: dict[str, int]) -> dict[str, dict[str, int]]:
    for name in sorted(source.keys() | restored.keys()):
        if source.get(name) != restored.get(name):
            raise ValueError(f"{name} : source={source.get(name)}, restauré={restored.get(name)}")
    return {name: {"source": count, "restored": restored[name]} for name, count in source.items()}


def write_report(
    root: Path, postgres_dump: Path, mongo_dump: Path, tables: dict[str, dict[str, int]], products: dict[str, int]
) -> None:
    report = {
        "postgres": {
            "target_empty_before": True,
            "dump_path": postgres_dump.relative_to(root).as_posix(),
            "tables": tables,
        },
        "mongo": {
            "target_empty_before": True,
            "dump_path": mongo_dump.relative_to(root).as_posix(),
            "source_database": SOURCE,
            "products": products,
        },
    }
    temporary = postgres_dump.with_name("restore-report.json.tmp")
    try:
        temporary.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        temporary.replace(root / BACKUPS / "restore-report.json")
    finally:
        temporary.unlink(missing_ok=True)


def dump(command: list[str], path: Path) -> None:
    try:
        with path.open("wb") as stream:
            run(command, stdout=stream)
        if not path.stat().st_size:
            raise RuntimeError(f"Archive vide : {path.relative_to(ROOT)}")
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def restore(command: list[str], path: Path) -> None:
    with path.open("rb") as stream:
        run(command, stdin=stream)


def check_restore() -> None:
    backups = ROOT / BACKUPS
    backups.mkdir(parents=True, exist_ok=True)
    commands = archive_commands()
    with ExitStack() as cleanup:
        postgres_query("postgres", f"CREATE DATABASE {POSTGRES_TARGET} TEMPLATE template0")
        cleanup.callback(postgres_query, "postgres", f"DROP DATABASE {POSTGRES_TARGET}")
        if postgres_query(POSTGRES_TARGET, POSTGRES_EMPTY) != "t":
            raise RuntimeError(f"La base PostgreSQL {POSTGRES_TARGET} contient déjà des objets")
        if mongo_query(f"db.getMongo().getDBNames().includes('{MONGO_TARGET}')") != "false":
            raise RuntimeError(f"La base MongoDB {MONGO_TARGET} existe déjà")

        source_tables = postgres_counts(SOURCE)
        for table, count in source_tables.items():
            if count == 0:
                raise ValueError(f"Source vide : la table PostgreSQL {table} ne contient aucune ligne")
        source_products = {"products": mongo_count(SOURCE)}
        if source_products["products"] == 0:
            raise ValueError("Source vide : la collection MongoDB products ne contient aucun document")

        directory = Path(mkdtemp(prefix="restore-", dir=backups))
        postgres_dump = directory / "postgres.dump"
        mongo_dump = directory / "mongo.archive"

        dump(commands["postgres"][0], postgres_dump)
        dump(commands["mongo"][0], mongo_dump)

        restore(commands["postgres"][1], postgres_dump)
        cleanup.callback(mongo_query, f"""
            const result = db.getSiblingDB('{MONGO_TARGET}').dropDatabase();
            if (result.ok !== 1) throw new Error(JSON.stringify(result));
        """)
        restore(commands["mongo"][1], mongo_dump)
        tables = compare_counts(source_tables, postgres_counts(POSTGRES_TARGET))
        products = compare_counts(source_products, {"products": mongo_count(MONGO_TARGET)})["products"]

    write_report(ROOT, postgres_dump, mongo_dump, tables, products)
    print(f"Restauration vérifiée. Rapport dans {BACKUPS.as_posix()}/restore-report.json")


def main() -> int:
    try:
        check_restore()
    except (OSError, RuntimeError, ValueError, KeyboardInterrupt) as error:
        detail = "interruption" if isinstance(error, KeyboardInterrupt) else str(error)
        print(f"Vérification de restauration échouée : {detail}", file=sys.stderr)
        print(
            f"Après un arrêt brutal, vérifiez le projet Compose, puis supprimez manuellement les cibles "
            f"{POSTGRES_TARGET} (PostgreSQL) et {MONGO_TARGET} (MongoDB) si elles subsistent "
            "et appartiennent à cette vérification.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
