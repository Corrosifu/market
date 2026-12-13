"""Démontre la tolérance à la panne d'une instance de chaque service : deux instances derrière la gateway.

Pour chaque service, lance une seconde instance, vérifie que la gateway répartit les requêtes entre les deux,
arrête une instance et vérifie que les réponses restent sans erreur, puis la redémarre. Pile `core` démarrée.
`payment` n'est pas exposé par la gateway : on vérifie seulement ses deux instances saines.
"""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable

BASE = "http://localhost:8080"
REQUESTS = 40
HEALTHY_TIMEOUT_SECONDS = 120
DEMO_PASSWORD = "change-me-local"  # noqa: S105 -- valeur publique de démonstration locale (data/demo/orders.py).
# service -> (chemin servi par la gateway, requiert un jeton, codes qui prouvent que le service a répondu)
PROBES: dict[str, tuple[str | None, bool, set[int]]] = {
    "catalog": ("/v1/catalog/products?first=1", False, {200}),
    "order": ("/v1/orders/best-sellers?limit=1", False, {200}),
    "auth": ("/.well-known/jwks.json", False, {200}),
    "inventory": ("/v1/inventory/OFFER_SYN_ha_check", True, {200, 404}),
    "delivery": ("/v1/shipments/ha-check", True, {200, 404}),
    "payment": (None, False, set()),
}


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, check=False)  # noqa: S603


def compose(*args: str) -> str:
    done = run("docker", "compose", *args)
    if done.returncode != 0:
        raise SystemExit(f"docker compose {' '.join(args)} : {done.stderr.strip()[-200:]}")
    return done.stdout


def healthy(service: str) -> list[str]:
    rows = compose("--profile", "core", "ps", "--format", "{{.Name}} {{.Health}}", service).splitlines()
    return [row.split()[0] for row in rows if row.endswith(" healthy")]


def wait_for(service: str, count: int) -> list[str]:
    deadline = time.monotonic() + HEALTHY_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        names = healthy(service)
        if len(names) >= count:
            return names
        time.sleep(2)
    raise SystemExit(f"{service} : moins de {count} instances saines après {HEALTHY_TIMEOUT_SECONDS} s")


def token() -> str:
    body = json.dumps({"email": "admin@market.test", "password": DEMO_PASSWORD}).encode()
    request = urllib.request.Request(f"{BASE}/v1/auth/login", data=body, headers={"Content-Type": "application/json"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=10) as reply:  # noqa: S310
        return str(json.load(reply)["access_token"])


def burst(path: str, bearer: str | None) -> Counter[int]:
    codes: Counter[int] = Counter()
    headers = {"Authorization": f"Bearer {bearer}"} if bearer else {}
    for _ in range(REQUESTS):
        try:
            with urllib.request.urlopen(urllib.request.Request(BASE + path, headers=headers), timeout=5) as reply:  # noqa: S310
                codes[reply.status] += 1
        except urllib.error.HTTPError as error:
            codes[error.code] += 1
        except OSError:
            codes[0] += 1
    return codes


def logged_requests(names: list[str], since: str, marker: str) -> dict[str, int]:
    return {name: (lambda out: (out.stdout + out.stderr).count(marker))(run("docker", "logs", "--since", since, name))
            for name in names}


def check(service: str, bearer: str | None) -> bool:
    compose("--profile", "core", "up", "-d", "--no-recreate", "--scale", f"{service}=2", service)
    names = wait_for(service, 2)
    path, needs_token, accepted = PROBES[service]
    if path is None:
        print(f"{service:10} instances saines : {', '.join(names)} (service interne, non exposé par la gateway)")
        return True
    probe: Callable[[], Counter[int]] = lambda: burst(path, bearer if needs_token else None)  # noqa: E731
    marker = path.split("?")[0].rsplit("/", 1)[0] if service in {"inventory", "delivery"} else path.split("?")[0]
    start = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    first = probe()
    shares = logged_requests(names, start, marker)
    ok = set(first) <= accepted and all(count > 0 for count in shares.values())
    print(f"{service:10} deux instances : réponses {dict(first)}, servies par instance {shares}")
    victim = names[0]
    run("docker", "stop", victim)
    try:
        second = probe()
    finally:
        run("docker", "start", victim)
    ok = ok and set(second) <= accepted
    print(f"{service:10} {victim} arrêtée : réponses {dict(second)}")
    wait_for(service, 2)
    return ok


def main() -> int:
    bearer = token()
    results = {service: check(service, bearer) for service in PROBES}
    failed = [service for service, ok in results.items() if not ok]
    print("OK : chaque service exposé survit à l'arrêt d'une de ses deux instances." if not failed
          else f"ÉCHEC : {', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
