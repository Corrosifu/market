"""Cycle de panne et de reprise du circuit breaker avec l'horloge réelle et des durées courtes (moins de 5 s).

Complète `test_resilience.py` (horloge simulée) : ici le temps réel s'écoule, avec le scénario de
`scripts/preuve_circuit_breaker.py` dont les durées de production (réarmement 5 s) sont réduites.
"""
from __future__ import annotations

import statistics

import pytest
from market_common.resilience import CircuitState

from scripts.preuve_circuit_breaker import Profile, run_cycle

RESET = 0.3
POLL = 0.01
PROFILE = Profile(
    name="test",
    failure_threshold=3,
    reset_seconds=RESET,
    timeout_seconds=0.05,
    retry_attempts=3,
    backoff_seconds=0.01,
    bulkhead_max_concurrent=8,
    source="test",
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_breaker_opens_refuses_instantly_reopens_after_failed_trial_then_closes() -> None:
    # Dépendance muette : l'essai de la demi-ouverture dure le délai par appel (0,05 s) et reste observable ;
    # avec une connexion refusée il échouerait en moins d'une milliseconde, entre deux observations.
    cycle = await run_cycle(
        PROFILE, restore_after_open=0.05, reopen_first=True, down_mode="silent", poll_interval=POLL,
    )

    states = [state for _, state in cycle.transitions]
    assert states == [
        CircuitState.OPEN, CircuitState.HALF_OPEN, CircuitState.OPEN, CircuitState.HALF_OPEN, CircuitState.CLOSED,
    ]
    assert cycle.failures_before_open == PROFILE.failure_threshold
    refused = cycle.refused_immediately
    assert refused, "des appels doivent être refusés pendant l'ouverture"
    assert all(call.invoked == 0 for call in refused), "un refus ne doit pas atteindre la dépendance"
    assert statistics.median(call.duration for call in refused) < 0.02
    first_open, first_half_open = cycle.instants(CircuitState.OPEN)[0], cycle.instants(CircuitState.HALF_OPEN)[0]
    assert RESET - 0.01 <= first_half_open - first_open < RESET + 0.1  # 0,01 s : résolution d'observation
    trial_calls = [t for t, mode in cycle.invocations if mode != "up" and cycle.rel(t) >= first_half_open]
    assert len(trial_calls) == 1, "un seul appel d'essai part en demi-ouverture, et il échoue"


@pytest.mark.anyio
@pytest.mark.parametrize("restore_after_open", [0.05, 0.2])
async def test_recovery_time_is_bounded_by_reset_timeout(restore_after_open: float) -> None:
    cycle = await run_cycle(PROFILE, restore_after_open=restore_after_open, poll_interval=POLL)

    expected = RESET - restore_after_open
    assert expected - 0.02 <= cycle.recovery_seconds <= expected + 0.1
    assert cycle.recovery_seconds <= RESET + 0.1


@pytest.mark.anyio
async def test_silent_dependency_counts_timeouts_as_failures() -> None:
    cycle = await run_cycle(PROFILE, restore_after_open=0.05, down_mode="silent", poll_interval=POLL)

    assert cycle.failures_before_open == PROFILE.failure_threshold
    assert CircuitState.CLOSED in [state for _, state in cycle.transitions]
