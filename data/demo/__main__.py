"""Commandes du jeu v3. Les données restent dans le cache local et dans MongoDB et PostgreSQL."""
import argparse
import json
import math
import os
import subprocess
import sys
from pathlib import Path

from data.demo.errors import DatasetError
from data.demo.fetch import DownloadUnavailable, prepared_dataset
from data.demo.load import ROOT, load_profile
from data.demo.orders import DEFAULT_LOW_SHARE, run_orders
from data.demo.schemas import write_schemas
from data.demo.showcase import DEFAULT_PROMOTION_DAYS, SHOWCASE_FILE, apply_promotions, read_showcase
from data.demo.traffic import TrafficSettings, run_traffic

DIRECTORY = Path(__file__).resolve().parent


def _replay(package: Path, args: argparse.Namespace) -> int:
    tables = package / "tables"
    if os.name == "posix":
        # Le montage expose directement tables/ à l'UID 10001 du simulateur.
        tables.chmod(0o755)
        (tables / "event_deliveries.csv").chmod(0o644)
    command = ["docker", "compose", "run", "--rm", "-v", f"{tables}:/data:ro", "simulator",
               "--replay", "/data/event_deliveries.csv", "--speed", args.speed]
    for option in ("duplicate_rate", "max_delay_seconds", "seed"):
        value = getattr(args, option)
        if value is not None:
            command.extend(("--" + option.replace("_", "-"), value))
    if args.shuffle:
        command.append("--shuffle")
    result = subprocess.run(command, cwd=ROOT, check=False)  # noqa: S603 -- Docker et arguments séparés.
    if result.returncode:
        print(f"Rejeu du simulateur interrompu (code {result.returncode})", file=sys.stderr)
    return result.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="Jeu de démonstration Market v3")
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("fetch", "up-demo", "schemas"):
        actions.add_parser(action)
    load = actions.add_parser("load")
    load.add_argument("--profile", choices=["ci", "demo"], default="ci")
    replay = actions.add_parser("replay", help="Rejoue le flux bruité du paquet vérifié via le simulateur")
    replay.add_argument("--speed", default="20000")
    replay.add_argument("--duplicate-rate")
    replay.add_argument("--max-delay-seconds")
    replay.add_argument("--shuffle", action="store_true")
    replay.add_argument("--seed")
    orders = actions.add_parser("orders", help="Passe des commandes de démonstration via la gateway locale")
    orders.add_argument("--count", type=int, default=40)
    orders.add_argument("--interval", type=float, default=0.5)
    orders.add_argument("--seed", type=int)
    orders.add_argument("--low-share", type=float, default=DEFAULT_LOW_SHARE,
                        help="Part visée de références en stock faible, entre 0 et 1 (défaut 0.3)")
    traffic = actions.add_parser("traffic", help="Trafic continu pour la démonstration, jusqu'à Ctrl+C")
    traffic.add_argument("--reads-per-second", type=float, default=4)
    traffic.add_argument("--orders-per-minute", type=float, default=6, help="0 coupe les commandes")
    traffic.add_argument("--failure-share", type=float, default=0.2, help="Part des commandes au paiement refusé")
    traffic.add_argument("--events-every", type=float, default=30, help="Secondes entre deux lots Kafka (0 : aucun)")
    traffic.add_argument("--events", type=int, default=40, help="Événements par lot Kafka")
    traffic.add_argument("--burst-after", type=float, default=0,
                         help="Une rafale de saturation sur --hub après ce délai en secondes (0 : aucune)")
    traffic.add_argument("--hub", default="HUB-LOC-1")
    traffic.add_argument("--minutes", type=float, default=0, help="Durée, 0 jusqu'à Ctrl+C")
    traffic.add_argument("--seed", type=int)
    promotions = actions.add_parser("promotions", help="Applique les remises de démonstration de showcase.json")
    promotions.add_argument("--days", type=int, default=DEFAULT_PROMOTION_DAYS,
                            help=f"Durée des remises à partir de maintenant (défaut {DEFAULT_PROMOTION_DAYS} jours)")
    promotions.add_argument("--file", type=Path, default=SHOWCASE_FILE)
    args = parser.parse_args()
    if args.action == "promotions":
        try:
            entries = read_showcase(args.file)
            if not any(entry.promo_percent for entry in entries):
                print(f"Aucune remise à appliquer ({args.file.name} absent ou sans promo_percent).")
                return 0
            result = apply_promotions(entries, days=args.days)
        except (DatasetError, OSError, subprocess.TimeoutExpired) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(f"Remises appliquées : {result['promoted']} produits, {args.days} jours à partir de maintenant.")
        if result["missing"]:
            print(f"Sans offre GBP (ignorés) : {', '.join(result['missing'])}", file=sys.stderr)
        return 0
    if args.action == "traffic":
        rates = (args.reads_per_second, args.orders_per_minute, args.events_every, args.burst_after, args.minutes)
        if not all(math.isfinite(rate) and rate >= 0 for rate in rates) or args.events < 0:
            traffic.error("les rythmes, délais et durées doivent être des nombres positifs ou nuls")
        if not 0 <= args.failure_share <= 1:
            traffic.error("--failure-share doit être compris entre 0 et 1")
        return run_traffic(TrafficSettings(
            reads_per_second=args.reads_per_second, orders_per_minute=args.orders_per_minute,
            failure_share=args.failure_share, events_every_seconds=args.events_every,
            events_per_batch=args.events, burst_after_seconds=args.burst_after, burst_hub=args.hub,
            minutes=args.minutes, seed=args.seed))
    if args.action == "orders":
        if args.count < 1:
            orders.error("--count doit être strictement positif")
        if not math.isfinite(args.interval) or args.interval < 0:
            orders.error("--interval doit être un nombre positif ou nul")
        if not 0 <= args.low_share <= 1:
            orders.error("--low-share doit être compris entre 0 et 1")
        return run_orders(args.count, args.interval, args.seed, low_share=args.low_share)
    try:
        manifest = json.loads((DIRECTORY / "manifest.json").read_text(encoding="utf-8"))
        with prepared_dataset(manifest, DIRECTORY / ".cache") as package:
            if args.action in {"load", "up-demo"}:
                load_profile(package, "demo" if args.action == "up-demo" else args.profile, manifest)
            elif args.action == "schemas":
                write_schemas(package, DIRECTORY.parents[1] / "services/catalog/schemas")
            elif args.action == "replay":
                return _replay(package, args)
    except DownloadUnavailable as exc:
        if args.action == "up-demo":
            print(f"{exc}. Paquet indisponible, la pile continue avec les fixtures locales.", file=sys.stderr)
            return 0
        print(str(exc), file=sys.stderr)
        return 1
    except (DatasetError, OSError, subprocess.TimeoutExpired) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
