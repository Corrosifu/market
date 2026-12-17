"""Preuve mesurée du circuit breaker : ouverture, refus immédiats, demi-ouverture, fermeture, temps de reprise.

Horloge réelle, vraies classes de `market_common.resilience` (CircuitBreaker, RetryPolicy, Bulkhead, délai par appel,
composées par `call_resilient` comme dans les services). Seule la dépendance est fausse : un transport httpx simulé
qui refuse la connexion (ou reste muet) puis revient.

Usage : uv run --frozen python scripts/preuve_circuit_breaker.py [--profile order|dashboard] [--runs 10]
Les valeurs du profil `order` sont lues dans les défauts de `market_order.config.Settings`.
"""
from __future__ import annotations

import argparse
import asyncio
import platform
import statistics
import sys
import time
from dataclasses import dataclass, field

import httpx
from market_common.resilience import (
    Bulkhead,
    CallTimeoutError,
    CircuitBreaker,
    CircuitOpenError,
    CircuitState,
    RetryPolicy,
    call_resilient,
)

FAILURES = (CallTimeoutError, httpx.TransportError)
SAFETY_FACTOR = 4  # un cycle qui dépasse 4 fois (reset + délais) est abandonné : la preuve échoue au lieu de bloquer


@dataclass(frozen=True)
class Profile:
    name: str
    failure_threshold: int
    reset_seconds: float
    timeout_seconds: float
    retry_attempts: int
    backoff_seconds: float
    bulkhead_max_concurrent: int
    source: str


def order_profile() -> Profile:
    """Défauts de la configuration du service order (champs de `Settings`, sans instancier ni lire l'environnement)."""
    from market_order.config import Settings

    fields = Settings.model_fields
    return Profile(
        name="order",
        failure_threshold=fields["breaker_failure_threshold"].default,
        reset_seconds=fields["breaker_reset_seconds"].default,
        timeout_seconds=fields["payment_timeout_seconds"].default,
        retry_attempts=fields["retry_attempts"].default,
        backoff_seconds=fields["retry_backoff_seconds"].default,
        bulkhead_max_concurrent=fields["bulkhead_max_concurrent"].default,
        source="services/order/src/market_order/config.py (défauts de Settings)",
    )


def dashboard_profile() -> Profile:
    """Valeurs de `HttpSource` (services/dashboard_api/.../adapters/http.py:64-67 et :90) ; RetryPolicy par défaut."""
    retry_defaults = RetryPolicy(retry_on=FAILURES)
    return Profile(
        name="dashboard",
        failure_threshold=3,
        reset_seconds=5,
        timeout_seconds=1.5,
        retry_attempts=retry_defaults.attempts,
        backoff_seconds=retry_defaults.backoff_seconds,
        bulkhead_max_concurrent=8,
        source="services/dashboard_api/src/market_dashboard_api/adapters/http.py (constantes en dur)",
    )


class FakeDependency:
    """Dépendance HTTP simulée : `up` répond, `refused` refuse la connexion, `silent` ne répond jamais."""

    def __init__(self, latency_seconds: float = 0.005) -> None:
        self.mode = "up"
        self.latency_seconds = latency_seconds
        self.invocations: list[tuple[float, str]] = []  # (instant, mode au moment de l'appel)
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle), base_url="http://dependance")

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        self.invocations.append((time.perf_counter(), self.mode))
        if self.mode == "refused":
            raise httpx.ConnectError("connexion refusée", request=request)
        if self.mode == "silent":
            await asyncio.sleep(3600)
        await asyncio.sleep(self.latency_seconds)
        return httpx.Response(200, json={"ok": True})

    async def ping(self) -> httpx.Response:
        return await self.client.get("/ping")


@dataclass
class CallRecord:
    started: float
    duration: float
    kind: str  # ok | failed | refused | failed_then_refused
    invoked: int  # nombre d'appels réels de la dépendance pendant cet appel


@dataclass
class CycleResult:
    profile: Profile
    down_mode: str
    reopen_first: bool
    transitions: list[tuple[float, CircuitState]] = field(default_factory=list)  # instants relatifs à la panne
    calls: list[CallRecord] = field(default_factory=list)  # instants absolus
    invocations: list[tuple[float, str]] = field(default_factory=list)
    down_at: float = 0.0
    restored_at: float | None = None
    first_success_at: float | None = None

    def rel(self, instant: float) -> float:
        return instant - self.down_at

    def instants(self, state: CircuitState) -> list[float]:
        return [t for t, s in self.transitions if s is state]

    @property
    def opened_at(self) -> float:
        return self.instants(CircuitState.OPEN)[0]

    @property
    def failures_before_open(self) -> int:
        limit = self.down_at + self.opened_at
        return sum(1 for t, mode in self.invocations if mode != "up" and t < limit)

    @property
    def refused_immediately(self) -> list[CallRecord]:
        return [c for c in self.calls if c.kind == "refused"]

    @property
    def recovery_seconds(self) -> float:
        if self.restored_at is None or self.first_success_at is None:
            raise ValueError("cycle inachevé : pas de reprise mesurée")
        return self.first_success_at - self.restored_at


async def _watch(breaker: CircuitBreaker, out: list[tuple[float, CircuitState]], stop: asyncio.Event) -> None:
    """Note chaque changement d'état observable (`breaker.state`) avec une résolution d'environ 1 ms."""
    last: CircuitState | None = None
    while not stop.is_set():
        state = breaker.state
        if state is not last:
            out.append((time.perf_counter(), state))
            last = state
        await asyncio.sleep(0.001)


async def run_cycle(
    profile: Profile,
    *,
    restore_after_open: float,
    down_mode: str = "refused",
    reopen_first: bool = False,
    poll_interval: float = 0.05,
) -> CycleResult:
    """Panne, ouverture, refus immédiats, reprise de la dépendance, demi-ouverture, essai, fermeture.

    `restore_after_open` : délai entre l'ouverture (la dernière si `reopen_first`) et la reprise de la dépendance.
    `reopen_first` : la dépendance reste en panne pendant le premier essai, qui échoue et rouvre le circuit.
    Un appel client est émis toutes les `poll_interval` secondes : c'est la résolution de la mesure de reprise.
    """
    dependency = FakeDependency()
    breaker = CircuitBreaker(
        f"preuve-{profile.name}",
        failure_threshold=profile.failure_threshold,
        reset_timeout_seconds=profile.reset_seconds,
        failure_types=FAILURES,
        clock=time.perf_counter,
    )
    bulkhead = Bulkhead(breaker.name, max_concurrent=profile.bulkhead_max_concurrent)
    retry = RetryPolicy(retry_on=FAILURES, attempts=profile.retry_attempts, backoff_seconds=profile.backoff_seconds)
    raw_transitions: list[tuple[float, CircuitState]] = []
    stop = asyncio.Event()
    watcher = asyncio.create_task(_watch(breaker, raw_transitions, stop))
    result = CycleResult(profile=profile, down_mode=down_mode, reopen_first=reopen_first)

    async def client_call() -> CallRecord:
        before = len(dependency.invocations)
        started = time.perf_counter()
        kind = "ok"
        try:
            await call_resilient(
                dependency.ping,
                idempotent=True,
                timeout_seconds=profile.timeout_seconds,
                retry=retry,
                breaker=breaker,
                bulkhead=bulkhead,
            )
        except CircuitOpenError:
            kind = "refused" if len(dependency.invocations) == before else "failed_then_refused"
        except FAILURES:
            kind = "failed"
        record = CallRecord(started, time.perf_counter() - started, kind, len(dependency.invocations) - before)
        result.calls.append(record)
        return record

    try:
        for _ in range(5):  # régime nominal : la dépendance répond
            await client_call()
            await asyncio.sleep(poll_interval)
        result.down_at = time.perf_counter()
        dependency.mode = down_mode
        deadline = result.down_at + SAFETY_FACTOR * (profile.reset_seconds + profile.timeout_seconds * profile.retry_attempts)
        opens_needed = 2 if reopen_first else 1
        restore_at: float | None = None
        while time.perf_counter() < deadline:
            now = time.perf_counter()
            opens = [t for t, s in raw_transitions if s is CircuitState.OPEN]
            if restore_at is None and len(opens) >= opens_needed:
                restore_at = opens[opens_needed - 1] + restore_after_open
            if restore_at is not None and result.restored_at is None and now >= restore_at:
                dependency.mode = "up"
                result.restored_at = now
            record = await client_call()
            if result.restored_at is not None and record.kind == "ok" and record.started >= result.restored_at:
                result.first_success_at = record.started + record.duration
                break
            await asyncio.sleep(poll_interval)
        else:
            raise TimeoutError("le cycle n'a pas abouti : circuit jamais refermé")
        for _ in range(3):  # retour au régime nominal
            await client_call()
            await asyncio.sleep(poll_interval)
        await asyncio.sleep(0.01)
    finally:
        stop.set()
        await watcher
        await dependency.client.aclose()
    result.invocations = dependency.invocations
    result.transitions = [(t - result.down_at, s) for t, s in raw_transitions if t >= result.down_at]
    return result


def _ms(seconds: float) -> str:
    return f"{seconds * 1000:,.1f} ms".replace(",", " ")


def _s(seconds: float) -> str:
    return f"{seconds:.3f} s"


def describe_profile(profile: Profile) -> list[str]:
    return [
        f"Profil `{profile.name}` ({profile.source}) : seuil d'ouverture {profile.failure_threshold} échecs, "
        f"réarmement {profile.reset_seconds} s, délai par appel {profile.timeout_seconds} s, "
        f"{profile.retry_attempts} tentatives, attente {profile.backoff_seconds} s, bulkhead {profile.bulkhead_max_concurrent}.",
    ]


def describe_cycle(r: CycleResult) -> list[str]:
    """Tableau de la chronologie d'un cycle (instants relatifs à la panne, t = 0)."""
    if r.first_success_at is None or r.restored_at is None:
        raise ValueError("cycle inachevé : pas de reprise mesurée")
    opens = r.instants(CircuitState.OPEN)
    halves = r.instants(CircuitState.HALF_OPEN)
    closed = [t for t in r.instants(CircuitState.CLOSED) if t > opens[0]]
    refused = r.refused_immediately
    refused_latencies = [c.duration for c in refused]
    first_open_calls = [c for c in r.calls if r.rel(c.started) >= 0 and c.kind == "failed"]
    rows: list[tuple[str, str]] = [
        ("Panne de la dépendance (mode " + r.down_mode + ")", "t = 0"),
        ("Échecs réels avant ouverture (appels vers la dépendance)", str(r.failures_before_open)),
        (
            "Appels du client pour y arriver",
            f"{len(first_open_calls)} appel(s) échoué(s), {r.profile.retry_attempts} tentatives chacun au plus",
        ),
        ("Instant d'ouverture du circuit", _s(opens[0])),
        ("Appels refusés immédiatement (CircuitOpenError)", str(len(refused))),
        ("Appels réels vers la dépendance pendant ces refus", str(sum(c.invoked for c in refused))),
        (
            "Latence d'un refus (médiane / max)",
            f"{_ms(statistics.median(refused_latencies))} / {_ms(max(refused_latencies))}" if refused else "aucun refus",
        ),
        ("Instant de demi-ouverture (1re)", _s(halves[0]) if halves else "non observée"),
        ("Délai ouverture → demi-ouverture", _s(halves[0] - opens[0]) if halves else "non observé"),
    ]
    if r.reopen_first:
        trial = [t for t, mode in r.invocations if mode != "up" and r.rel(t) >= halves[0]]
        rows += [
            ("1er appel d'essai (dépendance toujours en panne)", _s(r.rel(trial[0])) if trial else "non observé"),
            ("Réouverture après essai raté", _s(opens[1]) if len(opens) > 1 else "non observée"),
        ]
    rows += [
        ("Reprise de la dépendance", _s(r.rel(r.restored_at))),
        ("Premier succès du client", _s(r.rel(r.first_success_at))),
        ("Fermeture du circuit (état CLOSED observé)", _s(closed[0]) if closed else "non observée"),
        ("Temps de reprise (reprise → premier succès)", _s(r.recovery_seconds)),
    ]
    width = max(len(label) for label, _ in rows)
    lines = [f"| {'Mesure'.ljust(width)} | Valeur |", f"| {'-' * width} | ------ |"]
    lines += [f"| {label.ljust(width)} | {value} |" for label, value in rows]
    return lines


def describe_transitions(r: CycleResult) -> list[str]:
    return [f"  t = {t:8.3f} s  {state.value}" for t, state in r.transitions]


async def prove(profile: Profile, runs: int, poll_interval: float) -> int:
    print(f"# Preuve du circuit breaker, profil {profile.name}")
    print(f"Python {platform.python_version()} sur {platform.system()} {platform.release()}, horloge time.perf_counter.")
    print("\n".join(describe_profile(profile)))
    print(f"Un appel client toutes les {poll_interval * 1000:.0f} ms (résolution de la mesure de reprise).\n")

    print("## Cycle détaillé : panne, ouverture, essai raté (réouverture), reprise, fermeture")
    detailed = await run_cycle(profile, restore_after_open=0.5, reopen_first=True, poll_interval=poll_interval)
    print("\n".join(describe_cycle(detailed)))
    print("\nTransitions observées :")
    print("\n".join(describe_transitions(detailed)))

    print("\n## Variante : dépendance muette (aucune réponse), le délai par appel s'applique")
    silent = await run_cycle(
        profile, restore_after_open=profile.reset_seconds / 2, down_mode="silent", poll_interval=poll_interval
    )
    print("\n".join(describe_cycle(silent)))

    print(f"\n## Temps de reprise, N = {runs} cycles (reprise de la dépendance étalée dans la fenêtre d'ouverture)")
    print("| Cycle | Reprise après l'ouverture | Temps de reprise | Refus immédiats |")
    print("| ----- | ------------------------- | ---------------- | --------------- |")
    recoveries: list[float] = []
    for index in range(runs):
        offset = profile.reset_seconds * (index + 0.5) / runs
        cycle = await run_cycle(profile, restore_after_open=offset, poll_interval=poll_interval)
        recoveries.append(cycle.recovery_seconds)
        print(f"| {index + 1} | {_s(offset)} | {_s(cycle.recovery_seconds)} | {len(cycle.refused_immediately)} |")
        sys.stdout.flush()
    print(
        f"\nTemps de reprise : médiane {_s(statistics.median(recoveries))}, "
        f"min {_s(min(recoveries))}, max {_s(max(recoveries))}."
    )
    bound = profile.reset_seconds + poll_interval + 0.1
    print(f"Borne attendue : réarmement {profile.reset_seconds} s + une période d'appel ; max observé "
          f"{'dans' if max(recoveries) <= bound else 'HORS de'} la borne ({_s(bound)}).")
    return 0 if max(recoveries) <= bound else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--profile", choices=("order", "dashboard"), default="order")
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--poll-ms", type=float, default=50)
    args = parser.parse_args()
    profile = order_profile() if args.profile == "order" else dashboard_profile()
    return asyncio.run(prove(profile, args.runs, args.poll_ms / 1000))


if __name__ == "__main__":
    raise SystemExit(main())
