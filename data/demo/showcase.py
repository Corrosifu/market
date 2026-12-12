"""Vitrine et remises de démonstration, lues de `data/demo/showcase.json` (liste d'objets).

Chaque objet porte au moins `id` (`PRD_…`), `titre` et `categorie` ; `promo_percent` (entier de 1 à 90) est
facultatif et sert à `make demo-promotions`. Fichier absent : aucune vitrine, rien ne change.
"""
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from data.demo.errors import DatasetError

SHOWCASE_FILE = Path(__file__).resolve().parent / "showcase.json"
DEFAULT_PROMOTION_DAYS = 14
MIN_PERCENT, MAX_PERCENT = 1, 90


@dataclass(frozen=True)
class ShowcaseEntry:
    id: str
    title: str
    category: str
    promo_percent: int | None = None


def read_showcase(path: Path = SHOWCASE_FILE) -> list[ShowcaseEntry]:
    """Entrées du fichier, dans l'ordre ; fichier absent : liste vide. Fichier mal formé : `DatasetError`."""
    if not path.is_file():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise DatasetError(f"{path.name} illisible : {error}") from error
    if not isinstance(rows, list):
        raise DatasetError(f"{path.name} doit contenir une liste d'objets")
    entries: list[ShowcaseEntry] = []
    for position, row in enumerate(rows, start=1):
        entries.append(_entry(path.name, position, row))
    if len({entry.id for entry in entries}) != len(entries):
        raise DatasetError(f"{path.name} : identifiants en double")
    return entries


def _entry(name: str, position: int, row: Any) -> ShowcaseEntry:
    where = f"{name}, entrée {position}"
    if not isinstance(row, dict):
        raise DatasetError(f"{where} : objet attendu")
    for field in ("id", "titre", "categorie"):
        if not isinstance(row.get(field), str) or not row[field].strip():
            raise DatasetError(f"{where} : champ « {field} » manquant")
    if not row["id"].startswith("PRD_"):
        raise DatasetError(f"{where} : identifiant PRD_… attendu")
    percent = row.get("promo_percent")
    if percent is not None and (isinstance(percent, bool) or not isinstance(percent, int)
                                or not MIN_PERCENT <= percent <= MAX_PERCENT):
        raise DatasetError(f"{where} : promo_percent doit être un entier de {MIN_PERCENT} à {MAX_PERCENT}")
    return ShowcaseEntry(row["id"], row["titre"], row["categorie"], percent)


def mark_showcase(products: Iterable[dict[str, Any]], entries: Iterable[ShowcaseEntry]) -> int:
    """Pose `showcase: true` sur les produits listés (les autres n'ont pas le champ) ; rend le nombre marqué.

    Le chargement remplace chaque document : le fichier reste la seule source de la vitrine, à chaque rechargement.
    """
    wanted = {entry.id for entry in entries}
    marked = 0
    for product in products:
        if product["_id"] in wanted:
            product["showcase"] = True
            marked += 1
        else:
            product.pop("showcase", None)
    return marked


PROMOTE = '''
const d = db.getSiblingDB("market");
const result = {promoted: 0, missing: []};
for (const item of items) {
    const offer = d.offers.find({product_id: item.id, currency: "GBP"}).sort({_id: 1}).limit(1).toArray()[0];
    if (!offer) { result.missing.push(item.id); continue; }
    d.offers.updateOne({_id: offer._id}, {$set: {promotion: {
        percent: NumberInt(item.percent), starts_at: new Date(item.starts), ends_at: new Date(item.ends)}}});
    result.promoted += 1;
}
print(JSON.stringify(result));
'''


def promotion_script(entries: Iterable[ShowcaseEntry], now: datetime, days: int) -> str | None:
    """Script `mongosh` posant une remise de `days` jours à partir de `now` ; `None` si aucune entrée n'en a une.

    Même offre que celle affichée par le catalogue (plus petit `_id` GBP) ; relancer refait la fenêtre à partir de
    `now` avec le même pourcentage : la commande est idempotente.
    """
    items = [{"id": entry.id, "percent": entry.promo_percent,
              "starts": int(now.timestamp() * 1000), "ends": int((now + timedelta(days=days)).timestamp() * 1000)}
             for entry in entries if entry.promo_percent is not None]
    if not items:
        return None
    return f"const items = {json.dumps(items)};\n{PROMOTE}"


def apply_promotions(entries: list[ShowcaseEntry], *, days: int = DEFAULT_PROMOTION_DAYS,
                     run: Callable[..., Any] | None = None, now: datetime | None = None) -> Mapping[str, Any]:
    from data.demo.load import mongo_shell, run_command  # import tardif : `load` importe ce module

    if days < 1:
        raise DatasetError("--days doit être supérieur ou égal à 1")
    script = promotion_script(entries, now or datetime.now(UTC), days)
    if script is None:
        return {"promoted": 0, "missing": []}
    output = mongo_shell(script, run or run_command)
    result: Mapping[str, Any] = json.loads(output.strip().splitlines()[-1])
    return result
