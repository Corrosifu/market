"""Commande ponctuelle de simulation ; le seul accès externe est Kafka."""
import argparse
import json
import logging
import math
import os
from collections.abc import Callable, Sequence
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from random import Random

from confluent_kafka import KafkaException
from market_common.logging import configure_logging

from market_simulator.events import count, hub_burst, lifecycle
from market_simulator.kafka import KafkaPublisher
from market_simulator.replay import replay
from market_simulator.simulation import Counters, Noise, Publisher, simulate

logger = logging.getLogger(__name__)


def finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise argparse.ArgumentTypeError("Valeur numérique finie exigée")
    return number


def occupancy_rate(value: str) -> Decimal:
    try:
        rate = Decimal(value)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError("Taux d'occupation attendu entre 0 et 1") from error
    if not rate.is_finite() or not 0 <= rate <= 1:
        raise argparse.ArgumentTypeError("Taux d'occupation attendu entre 0 et 1")
    return rate


def main(argv: Sequence[str] | None = None, *,
         publisher_factory: Callable[[str], Publisher] = KafkaPublisher) -> int:
    parser = argparse.ArgumentParser(description="Simulateur de transporteurs Market")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--scenario", choices=("lifecycle", "hub-burst", "count"))
    mode.add_argument("--replay", type=Path, help="CSV event_deliveries.csv du paquet")
    parser.add_argument("--shipment", action="append", default=[], help="Expédition, option répétable pour lifecycle")
    parser.add_argument("--hub", help="Identifiant du hub pour hub-burst")
    parser.add_argument("--occupancy", type=occupancy_rate, help="Taux d'occupation visé, entre 0 et 1")
    parser.add_argument("--capacity", type=int, help="Capacité du hub pour hub-burst (défaut 10)")
    parser.add_argument("--events", type=int, help="Nombre d'événements distincts pour count")
    parser.add_argument("--speed", type=finite_float, default=60, help="Facteur du rythme de rejeu (défaut 60)")
    parser.add_argument("--duplicate-rate", type=finite_float, default=0,
                        help="Probabilité 0..1 d'une copie supplémentaire par message source")
    parser.add_argument("--max-delay-seconds", type=finite_float, default=0, help="Retard injecté maximal")
    parser.add_argument("--shuffle", action="store_true", help="Désordre reproductible par blocs bornés")
    parser.add_argument("--seed", type=int, help="Graine des UUID des scénarios et du bruit")
    args = parser.parse_args(argv)
    counters = Counters()
    # Deux flux séparés : modifier le bruit ne modifie pas les UUID des événements d'origine.
    identities = Random(args.seed)  # noqa: S311 -- UUID de simulation reproductibles, aucun secret.
    noise_rng = Random(args.seed)  # noqa: S311 -- Bruit à graine explicitement demandé.
    try:
        noise = Noise(args.duplicate_rate, args.max_delay_seconds, args.shuffle)
        if args.speed <= 0:
            raise ValueError("--speed doit être strictement positif")
        if args.scenario == "lifecycle" and (not args.shipment or any(not value.strip() for value in args.shipment)):
            raise ValueError("--scenario lifecycle exige au moins un --shipment non vide")
        if args.scenario != "lifecycle" and args.shipment:
            raise ValueError("--shipment s'applique uniquement à lifecycle")
        if args.scenario != "hub-burst" and any(
            value is not None for value in (args.hub, args.occupancy, args.capacity)
        ):
            raise ValueError("--hub, --occupancy et --capacity s'appliquent uniquement à hub-burst")
        if args.scenario != "count" and args.events is not None:
            raise ValueError("--events s'applique uniquement à count")

        if args.replay is not None:
            source = replay(args.replay, counters)
        elif args.scenario == "hub-burst":
            if not args.hub or not args.hub.strip() or args.occupancy is None:
                raise ValueError("--scenario hub-burst exige --hub non vide et --occupancy")
            capacity = args.capacity if args.capacity is not None else 10
            if capacity <= 0:
                raise ValueError("--capacity doit être strictement positive")
            source = hub_burst(args.hub, args.occupancy, capacity, identities)
        elif args.scenario == "count":
            if args.events is None or args.events < 0:
                raise ValueError("--scenario count exige --events avec un entier positif ou nul")
            source = count(args.events, identities)
        else:
            source = lifecycle(args.shipment, identities)
    except ValueError as error:
        parser.error(str(error))
    configure_logging("simulator")
    logger.info("début de simulation ; mode=%s", "replay" if args.replay is not None else args.scenario)
    try:
        publisher = publisher_factory(os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092"))
        result = simulate(source, publisher, rng=noise_rng, noise=noise, speed=args.speed, counters=counters)
    except (OSError, ValueError, RuntimeError, KafkaException) as error:
        logger.error("simulation interrompue : %s", error)
        return 1
    print(json.dumps(asdict(result), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
