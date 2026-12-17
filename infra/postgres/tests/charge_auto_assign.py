"""Charge concurrente de l'affectation atomique d'un hub (code réel du service delivery).

Un hub LOCAL de capacité 300 ; 50 clients, chacun avec sa propre connexion PostgreSQL, prennent 285 puis 400 places
au total, avec deux requêtes du code de production : `take_place` (hub choisi) et `automatic_hub` (requête
`AUTO_ASSIGN`). Chaque appel est une transaction de `PostgresDelivery.transaction()`, donc le SQL exécuté est
celui du service, sans copie.

Contrôles : jamais plus de 300 places occupées (sondage concurrent + contrainte CHECK + état final), aucune place
perdue (occupation finale = nombre de succès ; avec 400 demandes, exactement 300 succès), et pour `take_place` les
compteurs renvoyés sont exactement 1..N, sans doublon ni trou.

Mesure : durée de chaque transaction (connexion déjà ouverte, départ synchronisé), médiane et p95 par requête, débit =
requêtes terminées / durée totale de la série. Ce n'est PAS une mesure de la pile de démonstration.

Variables : PGHOST, PGPORT, PGDATABASE (défaut market), DELIVERY_DB_PASSWORD. Code de sortie 1 en cas d'écart.
"""
import asyncio
import os
import statistics
import sys
import time
from dataclasses import dataclass

import asyncpg  # type: ignore[import-untyped]  # pas de stubs ; bibliothèque déjà utilisée par les services
from market_delivery.adapters.postgres import AUTO_ASSIGN, PostgresDelivery
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import create_async_engine

CAPACITY = 300
CLIENTS = 50
TOTALS = (285, 400)
REPETITIONS = 3
HUB = "HUB-CHARGE"


@dataclass
class Run:
    method: str
    total: int
    wall: float
    durations: list[float]
    successes: int
    refusals: int
    final_occupied: int
    max_seen: int
    counters: list[int]


def share(total: int, client: int) -> int:
    return total // CLIENTS + (1 if client < total % CLIENTS else 0)


async def seed(admin: asyncpg.Connection) -> None:
    await admin.execute("DELETE FROM delivery.hub_occupancy")
    await admin.execute("DELETE FROM delivery.hubs")
    await admin.execute(
        "INSERT INTO delivery.hubs (hub_id, name, kind, assignable) VALUES ($1, $1, 'LOCAL', true)", HUB)
    await admin.execute(
        "INSERT INTO delivery.hub_occupancy (hub_id, capacity, occupied) VALUES ($1, $2, 0)", HUB, CAPACITY)


async def one_run(engine_delivery: PostgresDelivery, admin: asyncpg.Connection, monitor: asyncpg.Connection,
                  method: str, total: int) -> Run:
    await admin.execute("UPDATE delivery.hub_occupancy SET occupied = 0, status = 'OPEN' WHERE hub_id = $1", HUB)
    start = asyncio.Event()
    stop = asyncio.Event()
    seen: list[int] = []

    async def poll() -> None:
        while not stop.is_set():
            seen.append(await monitor.fetchval("SELECT occupied FROM delivery.hub_occupancy WHERE hub_id = $1", HUB))
            await asyncio.sleep(0.002)

    async def client(index: int) -> tuple[list[float], list[int], int]:
        durations: list[float] = []
        counters: list[int] = []
        refusals = 0
        await start.wait()
        for _ in range(share(total, index)):
            began = time.perf_counter()
            async with engine_delivery.transaction() as tx:
                if method == "take_place":
                    hub = await tx.take_place(HUB)
                    if hub is None:
                        refusals += 1
                    else:
                        counters.append(hub.occupied)
                else:
                    assigned = await tx.automatic_hub()
                    if assigned is None:
                        refusals += 1
                    else:
                        counters.append(1)  # AUTO_ASSIGN ne renvoie que le hub : un succès
            durations.append(time.perf_counter() - began)
        return durations, counters, refusals

    poller = asyncio.create_task(poll())
    tasks = [asyncio.create_task(client(i)) for i in range(CLIENTS)]
    await asyncio.sleep(0.2)  # laisse chaque tâche atteindre le départ synchronisé
    began = time.perf_counter()
    start.set()
    results = await asyncio.gather(*tasks)
    wall = time.perf_counter() - began
    stop.set()
    await poller
    final = await admin.fetchval("SELECT occupied FROM delivery.hub_occupancy WHERE hub_id = $1", HUB)
    return Run(method, total, wall, [d for r in results for d in r[0]], sum(len(r[1]) for r in results),
               sum(r[2] for r in results), final, max(seen, default=0), [c for r in results for c in r[1]])


def check(run: Run) -> list[str]:
    problems = []
    expected = min(run.total, CAPACITY)
    if run.max_seen > CAPACITY or run.final_occupied > CAPACITY:
        problems.append(f"capacité dépassée (max vu {run.max_seen}, final {run.final_occupied})")
    if run.successes + run.refusals != run.total:
        problems.append(f"{run.successes} succès + {run.refusals} refus != {run.total} demandes")
    if run.final_occupied != run.successes:
        problems.append(f"place perdue ou créée : occupation finale {run.final_occupied} != {run.successes} succès")
    if run.successes != expected:
        problems.append(f"{run.successes} succès au lieu de {expected}")
    if run.method == "take_place" and sorted(run.counters) != list(range(1, run.successes + 1)):
        problems.append("compteurs renvoyés différents de 1..N (doublon ou trou)")
    return problems


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * len(ordered)))]


async def main() -> int:
    host, port = os.environ["PGHOST"], int(os.environ["PGPORT"])
    database = os.environ.get("PGDATABASE", "market")
    password = os.environ["DELIVERY_DB_PASSWORD"]
    url = URL.create("postgresql+asyncpg", username="delivery_svc", password=password, host=host, port=port,
                     database=database)
    engine = create_async_engine(url, pool_size=CLIENTS, max_overflow=0, hide_parameters=True)
    admin = await asyncpg.connect(host=host, port=port, database=database, user="delivery_svc", password=password)
    monitor = await asyncpg.connect(host=host, port=port, database=database, user="delivery_svc", password=password)
    delivery = PostgresDelivery(engine)
    problems: list[str] = []
    try:
        await seed(admin)
        server = await admin.fetchval("SHOW server_version")
        print(f"PostgreSQL {server}, hub {HUB} capacité {CAPACITY}, {CLIENTS} clients concurrents, "
              f"{REPETITIONS} répétitions ; AUTO_ASSIGN importé de market_delivery.adapters.postgres "
              f"({len(AUTO_ASSIGN.splitlines())} lignes SQL)")
        # Ouvre les 50 connexions du pool avant la mesure.
        connections = [await engine.connect() for _ in range(CLIENTS)]
        for connection in connections:
            await connection.close()
        await one_run(delivery, admin, monitor, "take_place", 285)  # échauffement, non compté
        print(f"\n{'méthode':<14} {'total':>5} {'rép':>3} {'succès':>6} {'refus':>5} {'occ.finale':>10} {'max vu':>6} "
              f"{'durée s':>8} {'débit req/s':>11} {'médiane ms':>10} {'p95 ms':>8} {'contrôle':>9}")
        summary: dict[tuple[str, int], list[Run]] = {}
        for method in ("take_place", "automatic_hub"):
            for total in TOTALS:
                for repetition in range(1, REPETITIONS + 1):
                    run = await one_run(delivery, admin, monitor, method, total)
                    summary.setdefault((method, total), []).append(run)
                    found = check(run)
                    problems += [f"{method} {total} rép {repetition} : {p}" for p in found]
                    print(f"{method:<14} {total:>5} {repetition:>3} {run.successes:>6} {run.refusals:>5} "
                          f"{run.final_occupied:>10} {run.max_seen:>6} {run.wall:>8.3f} "
                          f"{(run.successes + run.refusals) / run.wall:>11.0f} "
                          f"{statistics.median(run.durations) * 1000:>10.1f} "
                          f"{percentile(run.durations, 0.95) * 1000:>8.1f} {'OK' if not found else 'ECART':>9}")
        print("\nAgrégat des 3 répétitions (durées de toutes les requêtes mises ensemble) :")
        print(f"{'méthode':<14} {'total':>5} {'requêtes':>8} {'médiane ms':>10} {'p95 ms':>8} "
              f"{'débit médian req/s':>19}")
        for (method, total), runs in summary.items():
            durations = [d for r in runs for d in r.durations]
            rates = [(r.successes + r.refusals) / r.wall for r in runs]
            print(f"{method:<14} {total:>5} {len(durations):>8} {statistics.median(durations) * 1000:>10.1f} "
                  f"{percentile(durations, 0.95) * 1000:>8.1f} {statistics.median(rates):>19.0f}")
    finally:
        await monitor.close()
        await admin.close()
        await engine.dispose()
    print()
    if problems:
        print(f"ECHEC : {len(problems)} écart(s)")
        for line in problems:
            print(f"  - {line}")
        return 1
    print("OK : capacité jamais dépassée, aucune place perdue, toutes les séries conformes")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
