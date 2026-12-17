# ruff: noqa: S608  (le SQL est assemblé avec des constantes de ce script et des noms lus du catalogue, jamais une entrée)
"""Matrice d'accès réelle des rôles SQL : chaque rôle se connecte et tente chaque opération.

Complète `check-isolation.sql` (qui lit le catalogue) par des tentatives réelles sur une base où les scripts
`infra/postgres/init/` et les migrations des services ont été rejoués. Chaque tentative est annulée (ROLLBACK).
Les mots de passe viennent de l'environnement (mêmes noms que `.env.example`) ; aucun n'est affiché.

Variables : PGHOST, PGPORT, PGDATABASE (défaut market), AUTH_DB_PASSWORD, ORDERS_DB_PASSWORD,
INVENTORY_DB_PASSWORD, PAYMENT_DB_PASSWORD, DELIVERY_DB_PASSWORD, REALTIME_DB_PASSWORD, HIVE_DB_PASSWORD,
DASHBOARD_DB_PASSWORD. Code de sortie 1 si un résultat diffère de l'attendu.
"""
import asyncio
import os
import sys
from dataclasses import dataclass

import asyncpg  # type: ignore[import-untyped]  # pas de stubs ; bibliothèque déjà utilisée par les services

PERMISSION_DENIED = "42501"
CHECK_VIOLATION = "23514"

# rôle -> (schéma propre, variable du mot de passe)
ROLES = {
    "auth_svc": ("auth", "AUTH_DB_PASSWORD"),
    "orders_svc": ("orders", "ORDERS_DB_PASSWORD"),
    "inventory_svc": ("inventory", "INVENTORY_DB_PASSWORD"),
    "payment_svc": ("payment", "PAYMENT_DB_PASSWORD"),
    "delivery_svc": ("delivery", "DELIVERY_DB_PASSWORD"),
    "realtime_svc": ("realtime", "REALTIME_DB_PASSWORD"),
    "hive_svc": ("hive_svc", "HIVE_DB_PASSWORD"),
    "dashboard_svc": ("realtime", "DASHBOARD_DB_PASSWORD"),
}
# schéma -> (table, colonne) servant aux tentatives ; hive_svc et public n'ont pas de table.
TARGETS = {
    "auth": ("users", "role"),
    "orders": ("orders", "status"),
    "inventory": ("stock", "available"),
    "payment": ("payments", "status"),
    "delivery": ("hubs", "name"),
    "realtime": ("ingested_events", "hub_id"),
    "hive_svc": ("absent", "x"),
    "public": ("absent", "x"),
}
OPERATIONS = ("SELECT", "INSERT", "UPDATE", "DELETE", "CREATE")
# Seuls cas où le schéma lui-même est ouvert en USAGE à un autre rôle (le refus vient alors de la table).
USAGE_EXCEPTIONS = {("realtime_svc", "delivery"), ("dashboard_svc", "realtime")}


@dataclass(frozen=True)
class Outcome:
    refused: bool
    detail: str

    @property
    def cell(self) -> str:
        return "REFUSE" if self.refused else "ok"


async def attempt(conn: asyncpg.Connection, sql: str) -> Outcome:
    """Exécute `sql` dans une transaction toujours annulée ; REFUSE = SQLSTATE 42501."""
    transaction = conn.transaction()
    await transaction.start()
    try:
        await conn.execute(sql)
    except asyncpg.PostgresError as error:
        if error.sqlstate == PERMISSION_DENIED:
            return Outcome(True, str(error))
        return Outcome(False, f"droit accordé, échec ensuite : {error.sqlstate} {type(error).__name__}")
    else:
        return Outcome(False, "exécuté")
    finally:
        await transaction.rollback()


def statement(operation: str, schema: str) -> str:
    table, column = TARGETS[schema]
    name = f"{schema}.{table}"
    return {
        "SELECT": f"SELECT 1 FROM {name} LIMIT 0",
        "INSERT": f"INSERT INTO {name} DEFAULT VALUES",
        "UPDATE": f"UPDATE {name} SET {column} = {column} WHERE false",
        "DELETE": f"DELETE FROM {name} WHERE false",
        "CREATE": f"CREATE TABLE {schema}.ec1_probe (id integer)",
    }[operation]


def expected_refused(role: str, schema: str) -> bool:
    # dashboard_svc : USAGE sur realtime et SELECT sur deux tables seulement ; la table sondée n'en fait pas partie.
    # realtime_svc : USAGE sur delivery et SELECT sur deux colonnes ; `hubs` n'en fait pas partie.
    return role == "dashboard_svc" or schema != ROLES[role][0]


async def connect(role: str) -> asyncpg.Connection:
    return await asyncpg.connect(
        host=os.environ["PGHOST"], port=int(os.environ["PGPORT"]), database=os.environ.get("PGDATABASE", "market"),
        user=role, password=os.environ[ROLES[role][1]], timeout=10)


async def matrix(failures: list[str]) -> None:
    print("## Matrice rôle x schéma x opération (ok = droit accordé ; REFUSE = permission denied, SQLSTATE 42501)")
    print(f"{'rôle':<14} {'schéma':<10} " + " ".join(f"{op:<7}" for op in OPERATIONS) + " attendu")
    for role in ROLES:
        conn = await connect(role)
        try:
            for schema in TARGETS:
                results = [await attempt(conn, statement(op, schema)) for op in OPERATIONS]
                wanted = expected_refused(role, schema)
                good = [r.refused == wanted for r in results]
                if wanted and (role, schema) in USAGE_EXCEPTIONS:
                    label = "attendu : USAGE du schéma accordé (exception) ; refus sur la table, CREATE refusé"
                    good = [g and ("for schema" if op == "CREATE" else "for table") in r.detail
                            for g, r, op in zip(good, results, OPERATIONS, strict=True)]
                elif wanted:
                    label = "attendu : refus au niveau du schéma (pas de USAGE)"
                    good = [g and "for schema" in r.detail for g, r in zip(good, results, strict=True)]
                else:
                    label = "attendu : propre schéma, tout accordé"
                mark = "" if all(good) else "  <-- ECART"
                print(f"{role:<14} {schema:<10} " + " ".join(f"{r.cell:<7}" for r in results) + f" {label}{mark}")
                for op, r, g in zip(OPERATIONS, results, good, strict=True):
                    if not g:
                        failures.append(f"{role} {schema} {op}: {r.detail}")
        finally:
            await conn.close()


async def expect(conn: asyncpg.Connection, label: str, sql: str, *, refused: bool, failures: list[str]) -> None:
    outcome = await attempt(conn, sql)
    status = "REFUSE" if outcome.refused else "ok"
    verdict = "conforme" if outcome.refused == refused else "ECART"
    print(f"  {status:<7} {label:<64} attendu {'REFUSE' if refused else 'ok':<7} {verdict}")
    if outcome.refused != refused:
        failures.append(f"{label}: {outcome.detail}")


async def realtime_exception(failures: list[str]) -> None:
    print("\n## Exception 1 : realtime_svc lit delivery.hub_occupancy(hub_id, capacity) (delivery 0003)")
    conn = await connect("realtime_svc")
    try:
        await expect(conn, "SELECT hub_id, capacity FROM delivery.hub_occupancy",
                     "SELECT hub_id, capacity FROM delivery.hub_occupancy LIMIT 0", refused=False, failures=failures)
        for column in ("occupied", "status", "updated_at"):
            await expect(conn, f"SELECT {column} FROM delivery.hub_occupancy",
                         f"SELECT {column} FROM delivery.hub_occupancy LIMIT 0", refused=True, failures=failures)
        await expect(conn, "SELECT * FROM delivery.hub_occupancy",
                     "SELECT * FROM delivery.hub_occupancy LIMIT 0", refused=True, failures=failures)
        await expect(conn, "SELECT hub_id ... WHERE occupied > 0 (filtre sur colonne non accordée)",
                     "SELECT hub_id FROM delivery.hub_occupancy WHERE occupied > 0", refused=True, failures=failures)
        await expect(conn, "UPDATE delivery.hub_occupancy SET capacity = capacity",
                     "UPDATE delivery.hub_occupancy SET capacity = capacity WHERE false",
                     refused=True, failures=failures)
        await expect(conn, "INSERT INTO delivery.hub_occupancy",
                     "INSERT INTO delivery.hub_occupancy (hub_id) VALUES ('x')", refused=True, failures=failures)
        await expect(conn, "DELETE FROM delivery.hub_occupancy",
                     "DELETE FROM delivery.hub_occupancy WHERE false", refused=True, failures=failures)
        await expect(conn, "CREATE TABLE delivery.ec1_probe",
                     "CREATE TABLE delivery.ec1_probe (id integer)", refused=True, failures=failures)
        # Toutes les autres tables du schéma delivery (partitions comprises), lecture et écriture.
        columns = {row["relname"]: row["attname"] for row in await conn.fetch(
            """SELECT c.relname, a.attname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
               JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = 1
               WHERE n.nspname = 'delivery' AND c.relkind IN ('r', 'p') AND c.relname <> 'hub_occupancy'
               ORDER BY c.relname""")}
        tables = list(columns)
        denied = {"SELECT": 0, "INSERT": 0, "UPDATE": 0}
        for table in tables:
            for operation, sql in (
                ("SELECT", f"SELECT * FROM delivery.{table} LIMIT 0"),
                ("INSERT", f"INSERT INTO delivery.{table} DEFAULT VALUES"),
                ("UPDATE", f"UPDATE delivery.{table} SET {columns[table]} = {columns[table]} WHERE false"),
            ):
                outcome = await attempt(conn, sql)
                if outcome.refused:
                    denied[operation] += 1
                else:
                    failures.append(f"realtime_svc a obtenu {operation} sur delivery.{table}: {outcome.detail}")
        print(f"  {len(tables)} autres tables/partitions de delivery : SELECT refusé {denied['SELECT']}, "
              f"INSERT refusé {denied['INSERT']}, UPDATE refusé {denied['UPDATE']}")
        if any(count != len(tables) for count in denied.values()):
            failures.append("realtime_svc a accès à une table de delivery autre que hub_occupancy")
    finally:
        await conn.close()


async def dashboard_exception(failures: list[str]) -> None:
    print("\n## Exception 2 : dashboard_svc lit realtime.stream_progress et hub_occupancy_window (04-dashboard.sh)")
    conn = await connect("dashboard_svc")
    try:
        allowed = ("stream_progress", "hub_occupancy_window")
        for table in allowed:
            await expect(conn, f"SELECT * FROM realtime.{table}", f"SELECT * FROM realtime.{table} LIMIT 0",
                         refused=False, failures=failures)
        others = [row["relname"] for row in await conn.fetch(
            """SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname = 'realtime' AND c.relkind IN ('r', 'p') AND c.relname <> ALL($1::text[])
               ORDER BY c.relname""", list(allowed))]
        for table in others:
            await expect(conn, f"SELECT * FROM realtime.{table}", f"SELECT * FROM realtime.{table} LIMIT 0",
                         refused=True, failures=failures)
        for table in allowed:
            await expect(conn, f"INSERT INTO realtime.{table}", f"INSERT INTO realtime.{table} DEFAULT VALUES",
                         refused=True, failures=failures)
            await expect(conn, f"DELETE FROM realtime.{table}", f"DELETE FROM realtime.{table} WHERE false",
                         refused=True, failures=failures)
            await expect(conn, f"TRUNCATE realtime.{table}", f"TRUNCATE realtime.{table}",
                         refused=True, failures=failures)
        await expect(conn, "CREATE TABLE realtime.ec1_probe", "CREATE TABLE realtime.ec1_probe (id integer)",
                     refused=True, failures=failures)
        await expect(conn, "SELECT * FROM delivery.hub_occupancy (autre schéma)",
                     "SELECT * FROM delivery.hub_occupancy LIMIT 0", refused=True, failures=failures)
    finally:
        await conn.close()


async def escalation(failures: list[str]) -> None:
    print("\n## Élévation de privilège : un rôle de service ne devient ni un autre rôle ni propriétaire de la base")
    conn = await connect("orders_svc")
    try:
        for target in ("inventory_svc", "postgres"):
            outcome = await attempt(conn, f"SET ROLE {target}")
            print(f"  orders_svc SET ROLE {target:<14} -> {'REFUSE' if outcome.refused else 'ok'}")
            if not outcome.refused:
                failures.append(f"orders_svc peut faire SET ROLE {target}")
        for sql in ("CREATE SCHEMA ec1_probe", "CREATE ROLE ec1_probe"):
            outcome = await attempt(conn, sql)
            print(f"  orders_svc {sql:<28} -> {'REFUSE' if outcome.refused else 'ok'}")
            if not outcome.refused:
                failures.append(f"orders_svc a pu exécuter {sql}")
        # CREATE DATABASE refuse toute transaction : tentative hors transaction.
        try:
            await conn.execute("CREATE DATABASE ec1_probe")
        except asyncpg.PostgresError as error:
            refused = error.sqlstate == PERMISSION_DENIED
            verdict = "REFUSE" if refused else "erreur " + str(error.sqlstate)
            print(f"  orders_svc {'CREATE DATABASE ec1_probe':<28} -> {verdict}")
            if not refused:
                failures.append(f"CREATE DATABASE : erreur inattendue {error.sqlstate}")
        else:
            failures.append("orders_svc a pu exécuter CREATE DATABASE")
            print("  orders_svc CREATE DATABASE ec1_probe -> ok (ECART)")
    finally:
        await conn.close()


async def other_databases() -> None:
    """Information seulement : init ne retire PUBLIC que sur la base market (REVOKE ALL ON DATABASE market)."""
    print("\n## Information : connexion d'un rôle de service aux autres bases du serveur (non évaluée comme écart)")
    for database in ("postgres", "template1"):
        try:
            conn = await asyncpg.connect(host=os.environ["PGHOST"], port=int(os.environ["PGPORT"]), database=database,
                                         user="orders_svc", password=os.environ["ORDERS_DB_PASSWORD"], timeout=10)
        except asyncpg.PostgresError as error:
            print(f"  orders_svc -> base {database:<10} connexion REFUSEE ({error.sqlstate})")
            continue
        try:
            create = await attempt(conn, "CREATE TABLE public.ec1_probe (id integer)")
            print(f"  orders_svc -> base {database:<10} connexion ok ; CREATE TABLE public.ec1_probe : "
                  f"{'REFUSE' if create.refused else 'ok'}")
        finally:
            await conn.close()


async def stock_check(failures: list[str]) -> None:
    print("\n## Contrainte CHECK de l'inventaire (migration 0001_stock : available >= 0 et reserved >= 0)")
    conn = await connect("inventory_svc")
    try:
        insert = "INSERT INTO inventory.stock (sku, available, reserved) VALUES ('S', {}, {})"
        cases = (
            ("INSERT available = -1 (refus attendu)", insert.format(-1, 0), "stock_available_nonnegative"),
            ("INSERT reserved = -1 (refus attendu)", insert.format(0, -1), "stock_reserved_nonnegative"),
            ("INSERT available = 0, reserved = 0 (accepté)", insert.format(0, 0), None),
            ("INSERT 2 puis UPDATE available - 3 (refus attendu)",
             insert.format(2, 0) + ";UPDATE inventory.stock SET available = available - 3 WHERE sku = 'S'",
             "stock_available_nonnegative"),
            ("INSERT 2 puis UPDATE available - 2 (accepté, 0)",
             insert.format(2, 0) + ";UPDATE inventory.stock SET available = available - 2 WHERE sku = 'S'", None),
        )
        for label, sql, constraint in cases:
            transaction = conn.transaction()
            await transaction.start()
            try:
                await conn.execute(sql)
                raised, name = False, None
            except asyncpg.CheckViolationError as error:
                raised, name = True, error.constraint_name
            finally:
                await transaction.rollback()
            conforme = raised == (constraint is not None) and (constraint is None or name == constraint)
            print(f"  {label:<52} -> {'CHECK violé ' + str(name) if raised else 'accepté':<42} "
                  f"{'conforme' if conforme else 'ECART'}")
            if not conforme:
                failures.append(f"inventaire : {label}")
    finally:
        await conn.close()


async def main() -> int:
    failures: list[str] = []
    await matrix(failures)
    await realtime_exception(failures)
    await dashboard_exception(failures)
    await escalation(failures)
    await other_databases()
    await stock_check(failures)
    print()
    if failures:
        print(f"ECHEC : {len(failures)} écart(s)")
        for line in failures:
            print(f"  - {line}")
        return 1
    print("OK : tous les résultats réels sont conformes à l'attendu")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
