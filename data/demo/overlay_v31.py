"""Surcouche déterministe du paquet Market v3 vers v3.1 (ADR 0001, amendement du 2026-12-06).

Bibliothèque standard seule. Entrée : le paquet v3 extrait (empreinte du ZIP déjà contrôlée).
Sortie : le paquet v3.1 extrait, son ZIP et un rapport de mesures avant/après.

Les paramètres ci-dessous sont ceux de l'amendement, fixés avant toute mesure. On ne les
ajuste pas selon le résultat : un changement exige un nouvel amendement daté.

Usage :
    python -I overlay_v31.py --source DOSSIER_V3 --out DOSSIER_V31 --translations products_fr.csv \
        --report overlay_v31_report.json --zip Market_English_v3.1.zip
"""

import argparse
import collections
import datetime as dt
import hashlib
import importlib
import json
import shutil
import statistics
import sys
import zipfile
from pathlib import Path

SEED = 20261206
CARRIERS = [  # (identifiant, libellé, facteur de vitesse, borne haute de la part cumulée)
    ("CARRIER_SYN_01", "Transporteur Standard (synthétique)", 1.00, 0.50),
    ("CARRIER_SYN_02", "Transporteur Express (synthétique)", 0.60, 0.70),
    ("CARRIER_SYN_03", "Transporteur Économique (synthétique)", 1.50, 1.00),
]
SLOW_HUBS = {"HUB_SYN_04": 2.0, "HUB_SYN_06": 1.4}
SLOW_SELLER_COUNT = 8
SLOW_SELLER_FACTOR = 3.0
FREEZE_DAYS = 14
HUB_NAMES_FR = {
    "Synthetic North Hub": "Hub Nord (synthétique)",
    "Synthetic Central Hub": "Hub Centre (synthétique)",
    "Synthetic South Hub": "Hub Sud (synthétique)",
    "Synthetic East Hub": "Hub Est (synthétique)",
    "Synthetic West Hub": "Hub Ouest (synthétique)",
    "Synthetic Coast Hub": "Hub Côte (synthétique)",
    "Synthetic Valley Hub": "Hub Vallée (synthétique)",
    "Synthetic Airport Hub": "Hub Aéroport (synthétique)",
}
TRANSLATION_FILE = "tables/product_translations_fr.csv"
CHANGES_FILE = "V31_CHANGES.md"


def _u(role, key):
    """Nombre dans [0, 1) dérivé de l'empreinte, sans état de générateur."""
    digest = hashlib.sha256(f"{SEED}|{role}|{key}".encode()).hexdigest()
    return int(digest[:12], 16) / float(16**12)


def _parse(value):
    return dt.datetime.fromisoformat(value)


def _iso(value):
    return value.isoformat(timespec="seconds")


def _round(value):
    return (value + dt.timedelta(microseconds=500000)).replace(microsecond=0)


def _percentile(values, share):
    ordered = sorted(values)
    if not ordered:
        return None
    index = (len(ordered) - 1) * share
    low = int(index)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (index - low)


def _load_generate(source):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(source))
    try:
        return importlib.import_module("generate")
    finally:
        sys.path.remove(str(source))


class Plan:
    """Calendrier recalculé d'un colis."""

    def __init__(self, shipment_id, created, handed):
        self.shipment_id = shipment_id
        self.carrier = CARRIERS[0][0]
        self.frozen = False
        self.reason = "etire"
        self.seller_factor = 1.0
        self.post_factor = 1.0
        self.carrier_factor = 1.0
        self.created = created
        self.handed = handed
        self.new_handed = handed

    def freeze(self, reason):
        self.frozen = True
        self.reason = reason
        self.carrier = CARRIERS[0][0]
        self.seller_factor = self.post_factor = self.carrier_factor = 1.0
        self.new_handed = self.handed

    def map(self, moment):
        if self.frozen:
            return moment
        if moment <= self.handed:
            return _round(self.created + (moment - self.created) * self.seller_factor)
        return _round(self.new_handed + (moment - self.handed) * self.post_factor)


def build_plans(shipments, events_by_shipment, seller_slow, checkpoint, data_end, scenario_hub):
    window_start = checkpoint - dt.timedelta(days=FREEZE_DAYS)
    window_end = checkpoint + dt.timedelta(days=FREEZE_DAYS)
    plans = {}
    for row in shipments:
        sid = row["shipment_id"]
        events = events_by_shipment[sid]
        handed = next(_parse(e["event_at"]) for e in events if e["event_type"] == "HANDED_TO_CARRIER")
        plan = Plan(sid, _parse(events[0]["event_at"]), handed)
        plans[sid] = plan
        if any(e["hub_id"] == scenario_hub and window_start <= _parse(e["event_at"]) <= window_end for e in events):
            plan.freeze("fenetre_hub_sature")
            continue
        draw = _u("carrier", sid)
        plan.carrier, _, plan.carrier_factor, _ = next(c for c in CARRIERS if draw < c[3])
        plan.seller_factor = SLOW_SELLER_FACTOR if row["seller_id"] in seller_slow else 1.0
        plan.post_factor = plan.carrier_factor * SLOW_HUBS.get(row["destination_hub_id"], 1.0)
        plan.new_handed = _round(plan.created + (plan.handed - plan.created) * plan.seller_factor)
        last = _parse(events[-1]["event_at"])
        if plan.map(last) > data_end:  # plafond : tout reste avant la fin des données d'origine
            fitted = (data_end - plan.new_handed) / (last - plan.handed)
            if fitted >= 1.0:
                plan.post_factor = fitted
                plan.reason = "plafonne"
            else:
                plan.freeze("hors_plafond")

    # Protection de la scène 2 : un colis étiré ne doit ni entrer dans la fenêtre du hub saturé,
    # ni changer l'occupation cumulée à ses bornes.
    def signature(events, mapper):
        before_start = before_end = in_window = 0
        for e in events:
            if e["hub_id"] != scenario_hub:
                continue
            moment = mapper(_parse(e["event_at"]))
            delta = int(e["occupancy_delta"])
            before_start += delta if moment < window_start else 0
            before_end += delta if moment <= window_end else 0
            in_window += window_start <= moment <= window_end
        return before_start, before_end, in_window

    for sid, plan in plans.items():
        if not plan.frozen and signature(events_by_shipment[sid], plan.map) != signature(
            events_by_shipment[sid], lambda m: m
        ):
            plan.freeze("signature_hub_sature")
    return plans


def measure(root, scenario_hub, checkpoint_text, frozen=frozenset(), ci_orders=300):
    """Mesures lues dans un paquet (v3 ou v3.1). Délai = HANDED_TO_CARRIER -> dernier événement, colis livrés."""
    generate = _load_generate(root)
    tables = {
        n: generate.load_csv(root / "tables" / f"{n}.csv")
        for n in ("shipments", "delivery_events", "hub_occupancy_history", "orders")
    }
    events_by_shipment = collections.defaultdict(list)
    for e in tables["delivery_events"]:
        events_by_shipment[e["shipment_id"]].append(e)
    ci_ids = set(sorted(o["order_id"] for o in tables["orders"])[:ci_orders])
    hours, days = {}, {}
    for s in tables["shipments"]:
        ev = sorted(events_by_shipment[s["shipment_id"]], key=lambda e: int(e["event_sequence"]))
        handed = _parse(next(e["event_at"] for e in ev if e["event_type"] == "HANDED_TO_CARRIER"))
        hours[s["shipment_id"]] = (handed - _parse(ev[0]["event_at"])).total_seconds() / 3600
        if s["status"] == "DELIVERED":
            days[s["shipment_id"]] = (_parse(ev[-1]["event_at"]) - handed).total_seconds() / 86400

    def stats(rows, label_of, use_frozen=True):
        groups = collections.defaultdict(list)
        for s in rows:
            if s["shipment_id"] in days and (use_frozen or s["shipment_id"] not in frozen):
                groups[label_of(s)].append(days[s["shipment_id"]])
        return {
            k: {"n": len(v), "p50": round(_percentile(v, 0.5), 2), "p90": round(_percentile(v, 0.9), 2)}
            for k, v in sorted(groups.items())
        }

    ci_ship = [s for s in tables["shipments"] if s["order_id"] in ci_ids]
    prep = collections.defaultdict(list)
    for s in tables["shipments"]:
        if s["shipment_id"] not in frozen:
            prep[s["seller_id"]].append(hours[s["shipment_id"]])
    prep_median = {k: statistics.median(v) for k, v in prep.items()}
    global_median = statistics.median(prep_median.values())
    slow = sorted(k for k, v in prep_median.items() if v >= 2.5 * global_median)
    ci_sellers = {s["seller_id"] for s in ci_ship}
    window_start = _parse(checkpoint_text) - dt.timedelta(days=FREEZE_DAYS)
    window_end = _parse(checkpoint_text) + dt.timedelta(days=FREEZE_DAYS)
    history = [r for r in tables["hub_occupancy_history"] if r["hub_id"] == scenario_hub]
    in_window = [r for r in history if window_start <= _parse(r["event_at"]) <= window_end]
    at_checkpoint = [r for r in history if r["event_at"] <= checkpoint_text]
    peaks = {}
    for r in tables["hub_occupancy_history"]:
        peaks[r["hub_id"]] = max(peaks.get(r["hub_id"], 0), float(r["occupancy_ratio"]))
    return {
        "shipments": len(tables["shipments"]),
        "frozen_shipments": len(frozen),
        "late_rate": round(sum(s["is_late"] == "True" for s in tables["shipments"]) / len(tables["shipments"]), 4),
        "carriers": dict(sorted(collections.Counter(s["carrier_id"] for s in tables["shipments"]).items())),
        "delay_days_all": stats(tables["shipments"], lambda s: "tous"),
        "delay_days_ci_profile": stats(ci_ship, lambda s: "tous"),
        "delay_days_by_carrier_unfrozen": stats(tables["shipments"], lambda s: s["carrier_id"], use_frozen=False),
        "delay_days_by_destination_hub_unfrozen": stats(
            tables["shipments"], lambda s: s["destination_hub_id"], use_frozen=False
        ),
        "preparation_hours_median_ci_profile": round(statistics.median(hours[s["shipment_id"]] for s in ci_ship), 2),
        "preparation_hours_median_global_unfrozen": round(global_median, 2),
        "preparation_slow_sellers_found": slow,
        "preparation_slow_sellers_in_ci_profile": sorted(set(slow) & ci_sellers),
        "scenario_hub_occupancy_at_checkpoint": at_checkpoint[-1]["occupancy"] if at_checkpoint else "0",
        "scenario_hub_window_rows": len(in_window),
        "scenario_hub_window_sha256": hashlib.sha256(
            "\n".join(",".join(r.values()) for r in in_window).encode()
        ).hexdigest(),
        "peak_occupancy_ratio_by_hub": {k: round(v, 3) for k, v in sorted(peaks.items())},
    }


def write_package(source, out, translations, scenario_hub, checkpoint_text):
    generate = _load_generate(source)
    load, write = generate.load_csv, generate.write_csv
    stats = json.loads((source / "quality" / "generation_stats.json").read_text(encoding="utf-8"))
    if stats["saturation_checkpoint"] != checkpoint_text:
        raise ValueError("point de contrôle de saturation différent de celui du paquet source")
    checkpoint = _parse(checkpoint_text)
    t = {
        n: load(source / "tables" / f"{n}.csv")
        for n in (
            "shipments",
            "shipment_items",
            "delivery_events",
            "event_deliveries",
            "hubs",
            "hub_snapshot",
            "reviews",
            "inventory_movements",
            "payments",
            "sellers",
        )
    }

    events_by_shipment = collections.defaultdict(list)
    for e in t["delivery_events"]:
        events_by_shipment[e["shipment_id"]].append(e)
    for evs in events_by_shipment.values():
        evs.sort(key=lambda e: int(e["event_sequence"]))
    data_end = max(_parse(e["event_at"]) for e in t["delivery_events"])
    slow_sellers = set(
        sorted((s["seller_id"] for s in t["sellers"]), key=lambda s: (_u("seller", s), s))[:SLOW_SELLER_COUNT]
    )
    plans = build_plans(t["shipments"], events_by_shipment, slow_sellers, checkpoint, data_end, scenario_hub)

    old_end, new_end = {}, {}
    shipments = []
    for s in t["shipments"]:
        p = plans[s["shipment_id"]]
        last = _parse(events_by_shipment[s["shipment_id"]][-1]["event_at"])
        old_end[s["order_id"]] = max(old_end.get(s["order_id"], last), last)
        new_end[s["order_id"]] = max(new_end.get(s["order_id"], p.map(last)), p.map(last))
        row = dict(s)
        row["carrier_id"] = p.carrier
        row["handed_to_carrier_at"] = _iso(p.new_handed)
        row["terminal_event_at"] = _iso(p.map(_parse(s["terminal_event_at"])))
        if p.frozen:
            estimated = _parse(s["estimated_delivery_at"])
        else:  # promesse nominale du transporteur : sans l'écart du hub ni du vendeur
            estimated = _round(p.new_handed + (_parse(s["estimated_delivery_at"]) - p.handed) * p.carrier_factor)
        row["estimated_delivery_at"] = _iso(estimated)
        row["is_late"] = str(_parse(row["terminal_event_at"]) > estimated)
        shipments.append(row)

    delivery_events, new_event_at = [], {}
    for e in t["delivery_events"]:
        row = dict(e, event_at=_iso(plans[e["shipment_id"]].map(_parse(e["event_at"]))))
        new_event_at[e["event_id"]] = row["event_at"]
        delivery_events.append(row)
    delivery_events.sort(key=lambda r: (r["event_at"], r["shipment_id"], int(r["event_sequence"])))

    stream = []
    for m in t["event_deliveries"]:
        offset = _parse(m["received_at"]) - _parse(m["event_at"])
        at = new_event_at[m["event_id"]]
        stream.append(dict(m, event_at=at, received_at=_iso(_parse(at) + offset)))
    stream.sort(key=lambda r: (r["received_at"], int(r["arrival_sequence"])))
    for number, row in enumerate(stream, 1):
        row["arrival_sequence"] = str(number)

    hubs = [dict(h, name=HUB_NAMES_FR.get(h["name"], h["name"])) for h in t["hubs"]]
    timeline, final, peaks, _ = generate.replay_events(delivery_events, hubs, checkpoint_text)
    snapshot = [
        dict(r, occupancy=str(final.get(r["hub_id"], 0)), peak_occupancy=str(peaks.get(r["hub_id"], 0)))
        for r in t["hub_snapshot"]
    ]

    item_shipment = {i["order_item_id"]: i["shipment_id"] for i in t["shipment_items"]}
    reviews = [
        dict(r, reviewed_at=_iso(_parse(r["reviewed_at"]) + (new_end[r["order_id"]] - old_end[r["order_id"]])))
        for r in t["reviews"]
    ]
    movements = [
        dict(m, occurred_at=_iso(plans[item_shipment[m["order_item_id"]]].map(_parse(m["occurred_at"]))))
        if m["movement_type"] in ("DISPATCH", "RETURN_RECEIVED")
        else dict(m)
        for m in t["inventory_movements"]
    ]
    payments = []
    for p in t["payments"]:
        row = dict(p)
        if p["payment_type"] == "REFUND":  # remboursement 3 h après la fin du colis
            end = _parse(p["payment_at"]) - dt.timedelta(hours=3)
            row["payment_at"] = _iso(plans[p["shipment_id"]].map(end) + dt.timedelta(hours=3))
        payments.append(row)

    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(source, out, ignore=shutil.ignore_patterns("__pycache__", "SHA256SUMS"))
    for name, rows in (
        ("shipments", shipments),
        ("delivery_events", delivery_events),
        ("event_deliveries", stream),
        ("hub_occupancy_history", timeline),
        ("hub_snapshot", snapshot),
        ("reviews", reviews),
        ("inventory_movements", movements),
        ("payments", payments),
        ("hubs", hubs),
    ):
        write(out / "tables" / f"{name}.csv", rows)
    write(
        out / "tables" / "carriers.csv",
        [{"carrier_id": c[0], "name": c[1], "provenance_kind": "synthetic"} for c in CARRIERS],
    )
    if translations is not None:
        write_translations(source, out, translations, generate)
    return plans, slow_sellers


def write_translations(source, out, translations, generate):
    products = [json.loads(line) for line in (source / "products.jsonl").read_text(encoding="utf-8").splitlines()]
    rows = generate.load_csv(translations)
    by_id = {r["product_id"]: r for r in rows}
    if not len(by_id) == len(rows) == len(products):
        raise ValueError("la table doit couvrir chaque produit exactement une fois")
    if set(by_id) != {p["_id"] for p in products}:
        raise ValueError("identifiants de produits différents")
    if not all(r["name_fr"].strip() and r["description_fr"].strip() for r in rows):
        raise ValueError("texte vide")
    ordered = [
        {
            "product_id": p["_id"],
            "name_fr": by_id[p["_id"]]["name_fr"],
            "description_fr": by_id[p["_id"]]["description_fr"],
            "provenance_kind": "translated_from_source_name"
            if p["product_origin"] == "real_source_name"
            else "synthetic_translation",
        }
        for p in products
    ]
    generate.write_csv(out / TRANSLATION_FILE, ordered)


def finalize(out, archive, notes):
    (out / CHANGES_FILE).write_text(notes, encoding="utf-8", newline="\n")
    key = lambda p: tuple(x.casefold() for x in p.relative_to(out).parts)  # noqa: E731
    paths = sorted(
        (p for p in out.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.name != "SHA256SUMS"), key=key
    )
    index = "".join(
        hashlib.sha256(p.read_bytes()).hexdigest() + "  " + "\\".join(p.relative_to(out).parts) + "\n" for p in paths
    )
    (out / "SHA256SUMS").write_text(index, encoding="utf-8", newline="\n")
    if archive is None:
        return None
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in sorted(paths + [out / "SHA256SUMS"], key=key):
            info = zipfile.ZipInfo(p.relative_to(out).as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            z.writestr(info, p.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return hashlib.sha256(archive.read_bytes()).hexdigest()


NOTES = (
    "# Surcouche v3.1\n\nCe paquet est le paquet Market v3 passé dans `overlay_v31.py` (dépôt Market, `data/demo/`), "
    "décrit par l'ADR 0001, amendement du 2026-12-06. Données synthétiques, `provenance_kind` inchangé.\n\n"
    "- Transporteurs : trois (Standard, Express, Économique), attribués par colis.\n"
    "- Délais : deux hubs de destination lents, huit vendeurs lents ; ces écarts sont injectés par la surcouche.\n"
    "- Colis du hub saturé (fenêtre de 14 jours autour du point de contrôle) : horodatages inchangés.\n"
    "- Tables recalculées : shipments, delivery_events, event_deliveries, hub_occupancy_history, hub_snapshot, "
    "reviews, "
    "inventory_movements, payments ; noms des hubs et des transporteurs en français.\n"
    "- Textes : `tables/product_translations_fr.csv` (nom et description en français). `products.jsonl` garde le nom "
    "anglais d'origine, que `verify.py` utilise pour classer les produits.\n"
    "- `SHA256SUMS` garde les séparateurs `\\` du paquet v3.\n"
)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--translations", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--zip", type=Path)
    args = parser.parse_args()
    source, out = args.source.resolve(), args.out.resolve()
    config = json.loads((source / "config.json").read_text(encoding="utf-8"))
    scenario_hub = config["saturation_scenario"]["hub_id"]
    checkpoint_text = json.loads((source / "quality" / "generation_stats.json").read_text(encoding="utf-8"))[
        "saturation_checkpoint"
    ]
    before = measure(source, scenario_hub, checkpoint_text)
    plans, slow_sellers = write_package(source, out, args.translations, scenario_hub, checkpoint_text)
    frozen = frozenset(sid for sid, p in plans.items() if p.frozen)
    after = measure(out, scenario_hub, checkpoint_text, frozen)
    digest = finalize(out, args.zip, NOTES)
    report = {
        "graine": SEED,
        "avant_v3": before,
        "apres_v31": after,
        "vendeurs_lents": sorted(slow_sellers),
        "hubs_lents": SLOW_HUBS,
        "colis_par_raison": dict(sorted(collections.Counter(p.reason for p in plans.values()).items())),
        "zip_sha256": digest,
    }
    if args.report:
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    print(json.dumps({"zip_sha256": digest, "colis_par_raison": report["colis_par_raison"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
