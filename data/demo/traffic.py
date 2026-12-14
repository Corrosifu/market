"""Trafic de démonstration continu : lectures, commandes, refus de paiement et événements Kafka.

Il fait bouger les courbes de l'onglet Observabilité et de Grafana pendant qu'on parle. Il passe par la
gateway locale comme un client, et lance le simulateur de transporteurs pour les événements Kafka.
"""

import json
import os
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from http.client import HTTPException
from random import Random
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request
from uuid import uuid4

from data.demo import orders
from data.demo.load import ROOT

SEARCHES = ("casque", "lampe", "chaise", "livre", "jouet", "café", "sac", "montre")
STATUS_EVERY_SECONDS = 10


@dataclass(frozen=True)
class TrafficSettings:
    reads_per_second: float = 4
    orders_per_minute: float = 6
    failure_share: float = 0.2
    events_every_seconds: float = 30
    events_per_batch: int = 40
    burst_after_seconds: float = 0
    burst_hub: str = "HUB-LOC-1"
    minutes: float = 0
    seed: int | None = None


@dataclass
class Tally:
    reads: Counter[str] = field(default_factory=Counter)
    orders: Counter[str] = field(default_factory=Counter)
    batches: Counter[str] = field(default_factory=Counter)

    def line(self, elapsed: float) -> str:
        return (f"[{int(elapsed // 60):02d}:{int(elapsed % 60):02d}] "
                f"lectures {self.reads['ok']} ok / {self.reads['ko']} ko · "
                f"commandes {self.orders['ok']} acceptées, {self.orders['failed_payment']} refus de paiement, "
                f"{self.orders['ko']} en erreur · "
                f"lots Kafka {self.batches['events']} · rafales {self.batches['burst']}")


class Every:
    """Échéancier : vrai à chaque période écoulée, sans rattraper un retard accumulé."""

    def __init__(self, period: float, start: float) -> None:
        self.period = period
        self.next = start if period > 0 else float("inf")

    def due(self, now: float) -> bool:
        if now < self.next:
            return False
        self.next += self.period
        if self.next <= now:  # en retard : on repart de maintenant au lieu d'enchaîner les envois
            self.next = now + self.period
        return True


def _send(gateway: str, path: str, *, token: str | None = None, body: object = None,
          headers: dict[str, str] | None = None) -> int:
    data = None if body is None else json.dumps(body).encode()
    request = Request(gateway + path, data=data, headers={  # noqa: S310 -- URL HTTP locale validée.
        "Accept": "application/json", **({"Content-Type": "application/json"} if data else {}), **(headers or {})})
    if token is not None:
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with orders._LOCAL_HTTP.open(request, timeout=10) as response:
            response.read()
            return int(response.status)
    except HTTPError as error:
        with error:
            return error.code


def _simulator(arguments: Sequence[str]) -> subprocess.Popen[bytes]:
    command = ["docker", "compose", "run", "--rm", "simulator", *arguments]
    # Docker et arguments séparés, valeurs fixées dans ce module ; le lot tourne pendant que le trafic continue.
    return subprocess.Popen(command, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603


def run_traffic(
    settings: TrafficSettings, *,
    send: Callable[..., int] = _send,
    simulator: Callable[[Sequence[str]], object] = _simulator,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    out: Callable[[str], None] = print,
) -> int:
    try:
        if os.environ.get("ENVIRONMENT") != "local":
            raise orders.DemoOrdersError("Trafic de démonstration refusé. Veuillez exporter ENVIRONMENT=local.")
        config = orders._settings()
        gateway = orders._local_gateway(config)
        skus, low_skus = orders._catalog_skus(gateway) if settings.orders_per_minute else ([], [])
        tokens = orders._login(gateway, config) if settings.orders_per_minute else []
        if settings.orders_per_minute and not (skus or low_skus):
            raise orders.DemoOrdersError("Le catalogue ne contient aucun SKU disponible.")
    except orders.DemoOrdersError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, ValueError, HTTPException):
        print("Impossible de contacter la gateway de démonstration.", file=sys.stderr)
        return 1

    rng = Random(settings.seed)  # noqa: S311 -- Trafic de démonstration, aucun usage de sécurité.
    start = clock()
    reads = Every(1 / settings.reads_per_second if settings.reads_per_second else 0, start)
    order = Every(60 / settings.orders_per_minute if settings.orders_per_minute else 0, start)
    events = Every(settings.events_every_seconds if settings.events_per_batch else 0, start)
    # Une seule rafale : la répéter ferait déborder le hub, dont l'occupation ne redescend qu'au seed.
    burst = Every(float("inf") if settings.burst_after_seconds else 0, start + settings.burst_after_seconds)
    status = Every(STATUS_EVERY_SECONDS, start + STATUS_EVERY_SECONDS)
    deadline = start + settings.minutes * 60 if settings.minutes else float("inf")
    tally = Tally()
    out("Trafic de démonstration lancé. Ctrl+C pour l'arrêter.")
    try:
        while (now := clock()) < deadline:
            if reads.due(now):
                query = {"limit": "20"} if rng.random() < 0.5 else {"limit": "10", "q": rng.choice(SEARCHES)}
                try:
                    ok = send(gateway, "/v1/catalog/products?" + urlencode(query)) == 200
                except (OSError, HTTPException):
                    ok = False
                tally.reads["ok" if ok else "ko"] += 1
            if order.due(now):
                failing = rng.random() < settings.failure_share
                headers = {"Idempotency-Key": str(uuid4()), **({"X-Simulate-Failure": "payment"} if failing else {})}
                try:
                    code = send(gateway, "/v1/orders", token=rng.choice(tokens), headers=headers,
                                body=orders.build_order(skus, rng, low_skus=low_skus))
                except (OSError, HTTPException):
                    code = 0
                tally.orders[("failed_payment" if failing else "ok") if 200 <= code < 300 else "ko"] += 1
            if events.due(now):
                simulator(["--scenario", "count", "--events", str(settings.events_per_batch),
                           "--duplicate-rate", "0.1"])
                tally.batches["events"] += 1
            if burst.due(now):
                simulator(["--scenario", "hub-burst", "--hub", settings.burst_hub, "--capacity", "300",
                           "--occupancy", "0.9"])
                tally.batches["burst"] += 1
            if status.due(now):
                out(tally.line(now - start))
            sleep(0.05)
    except KeyboardInterrupt:
        pass
    out("Arrêt. " + tally.line(clock() - start))
    return 0
