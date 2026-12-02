"""Génère des commandes de démonstration via la gateway locale."""

import json
import os
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from http.client import HTTPException, HTTPMessage
from pathlib import Path
from random import Random
from time import sleep
from typing import IO, TypedDict
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from data.demo.errors import DatasetError
from data.demo.local_settings import local_settings

ACCOUNTS = (
    ("customer@market.test", "DEMO_CUSTOMER_PASSWORD"),
    ("client@market.test", "DEMO_CLIENT_PASSWORD"),
)
# Même mot de passe de démonstration par défaut que le service auth dans docker-compose.yml.
DEMO_PASSWORD_DEFAULT = "change-me-local"  # noqa: S105 -- Valeur publique pour la démonstration locale.
DEFAULT_LOW_SHARE = 0.3
SETTINGS = ("MARKET_GATEWAY_URL", *(key for _, key in ACCOUNTS))
DOTENV = Path(__file__).resolve().parents[2] / ".env"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str,
    ) -> None:
        return None


# Un proxy ou une redirection pourrait faire sortir la requête de la boucle locale.
_LOCAL_HTTP = build_opener(ProxyHandler({}), _NoRedirect())


class OrderLine(TypedDict):
    sku: str
    quantity: int


class OrderBody(TypedDict):
    lines: list[OrderLine]


class DemoOrdersError(Exception):
    """Erreur dont le message peut être affiché sans révéler les données de la requête."""


def build_order(
    skus: Sequence[str], rng: Random, *, low_skus: Sequence[str] = (), low_share: float = DEFAULT_LOW_SHARE,
) -> OrderBody:
    size = rng.randint(1, min(4, len(skus) + len(low_skus)))
    if skus and low_skus:
        target = sum(rng.random() < low_share for _ in range(size))
        low_count = max(size - len(skus), min(target, len(low_skus)))
    else:
        low_count = size if low_skus else 0
    selected = rng.sample(skus, size - low_count) + rng.sample(low_skus, low_count)
    return {"lines": [{"sku": sku, "quantity": rng.randint(1, 3)} for sku in selected]}


def _settings() -> dict[str, str]:
    try:
        return local_settings(SETTINGS, DOTENV)
    except DatasetError as exc:
        raise DemoOrdersError(str(exc)) from None


def _local_gateway(settings: Mapping[str, str]) -> str:
    gateway = settings.get("MARKET_GATEWAY_URL", "http://127.0.0.1:8080").rstrip("/")
    message = "MARKET_GATEWAY_URL doit désigner localhost, 127.0.0.1 ou [::1] en HTTP."
    try:
        url = urlsplit(gateway)
        port = url.port
    except ValueError:
        raise DemoOrdersError(message) from None
    if (
        url.scheme != "http" or url.query or url.fragment or port == 0
        or not re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]+)?", url.netloc.lower())
    ):
        raise DemoOrdersError(message)
    return gateway


def _request(
    gateway: str, path: str, *, payload: OrderBody | dict[str, str] | None = None,
    token: str | None = None, key: str | None = None, read_body: bool = True,
) -> tuple[int, bytes]:
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    if key is not None:
        headers["Idempotency-Key"] = key
    request = Request(gateway + path, data=data, headers=headers)  # noqa: S310 -- URL HTTP locale validée.
    if token is not None:
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with _LOCAL_HTTP.open(request, timeout=15) as response:
            return response.status, response.read() if read_body else b""
    except HTTPError as error:
        with error:
            return error.code, b""


def _read(gateway: str, path: str, label: str, payload: dict[str, str] | None = None) -> dict[str, object]:
    status, raw = _request(gateway, path, payload=payload)
    if status != 200:
        raise DemoOrdersError(f"{label} indisponible (HTTP {status}).")
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeError):
        raise DemoOrdersError(f"Réponse invalide ({label}).") from None
    if not isinstance(body, dict):
        raise DemoOrdersError(f"Réponse invalide ({label}).")
    return dict(body)


def _catalog_skus(gateway: str) -> tuple[list[str], list[str]]:
    categories = _read(gateway, "/v1/catalog/categories", "Catégories").get("items")
    if not isinstance(categories, list) or not all(isinstance(category, str) for category in categories):
        raise DemoOrdersError("Réponse invalide (Catégories).")
    availability_by_sku: dict[str, object] = {}
    for query in ({"first": "50"}, *({"first": "50", "category": category} for category in sorted(set(categories)))):
        items = _read(gateway, "/v1/catalog/products?" + urlencode(query), "Catalogue").get("items")
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise DemoOrdersError("Réponse invalide (Catalogue).")
        for item in items:
            sku = item.get("sku")
            if isinstance(sku, str) and sku:
                availability_by_sku[sku] = item.get("availability")
    available = [sku for sku, availability in availability_by_sku.items() if availability == "available"]
    low = [sku for sku, availability in availability_by_sku.items() if availability == "low"]
    return available, low


def _login(gateway: str, settings: Mapping[str, str]) -> list[str]:
    passwords = {key: settings.get(key, DEMO_PASSWORD_DEFAULT) for _, key in ACCOUNTS}
    if any(not password for password in passwords.values()):
        raise DemoOrdersError("Renseignez DEMO_CUSTOMER_PASSWORD et DEMO_CLIENT_PASSWORD.")
    tokens = []
    for email, key in ACCOUNTS:
        token = _read(
            gateway, "/v1/auth/login", "Connexion de démonstration", {"email": email, "password": passwords[key]},
        ).get("access_token")
        if not isinstance(token, str) or not token:
            raise DemoOrdersError("Jeton absent de la réponse de connexion.")
        tokens.append(token)
    return tokens


def run_orders(count: int, interval: float, seed: int | None, *, low_share: float = DEFAULT_LOW_SHARE) -> int:
    try:
        if os.environ.get("ENVIRONMENT") != "local":
            raise DemoOrdersError("Commandes de démonstration refusées. Veuillez exporter ENVIRONMENT=local.")
        settings = _settings()
        gateway = _local_gateway(settings)
        skus, low_skus = _catalog_skus(gateway)
        if low_share == 0:
            low_skus = []
        if low_share == 1:
            skus = []
        if not (skus or low_skus):
            raise DemoOrdersError("Le catalogue ne contient aucun SKU disponible.")
        tokens = _login(gateway, settings)
    except DemoOrdersError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, ValueError, HTTPException):
        print("Impossible de contacter la gateway de démonstration.", file=sys.stderr)
        return 1

    rng = Random(seed)  # noqa: S311 -- Paniers reproductibles, clés d'idempotence générées par UUID.
    accepted = 0
    refused: Counter[int] = Counter()
    network_failures = 0
    for index in range(count):
        try:
            status, _ = _request(
                gateway, "/v1/orders", payload=build_order(skus, rng, low_skus=low_skus, low_share=low_share),
                token=tokens[index % len(tokens)],
                key=str(uuid4()), read_body=False,
            )
        except (OSError, ValueError, HTTPException):
            network_failures += 1
        else:
            if 200 <= status < 300:
                accepted += 1
            else:
                refused[status] += 1
        if interval and index + 1 < count:
            sleep(interval)

    print(f"Commandes acceptées : {accepted}.")
    by_status = ", ".join(f"HTTP {status} : {total}" for status, total in sorted(refused.items()))
    print(f"Commandes refusées : {by_status or '0'}.")
    if network_failures:
        print(f"Requêtes sans réponse HTTP : {network_failures}.")
    return int(network_failures > 0)
