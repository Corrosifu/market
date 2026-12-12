import json
import subprocess
from datetime import UTC, datetime, timedelta

import pytest

from data.demo.errors import DatasetError
from data.demo.showcase import ShowcaseEntry, apply_promotions, mark_showcase, promotion_script, read_showcase

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


def write(tmp_path, rows):
    path = tmp_path / "showcase.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


def row(identifier="PRD_a", **extra):
    return {"id": identifier, "titre": "Assiette", "categorie": "kitchen_dining", **extra}


def test_missing_file_means_no_showcase_and_no_change(tmp_path):
    assert read_showcase(tmp_path / "absent.json") == []
    products = [{"_id": "PRD_a", "title": "A"}]
    assert mark_showcase(products, []) == 0
    assert products == [{"_id": "PRD_a", "title": "A"}]


def test_entries_are_read_in_order_with_optional_percent(tmp_path):
    entries = read_showcase(write(tmp_path, [row("PRD_a", promo_percent=20), row("PRD_b")]))
    assert entries == [ShowcaseEntry("PRD_a", "Assiette", "kitchen_dining", 20),
                       ShowcaseEntry("PRD_b", "Assiette", "kitchen_dining", None)]


@pytest.mark.parametrize("rows", [
    {"id": "PRD_a"}, ["PRD_a"], [{"id": "PRD_a", "titre": "x"}], [row("SKU_a")],
    [row(promo_percent=0)], [row(promo_percent=91)], [row(promo_percent=True)], [row(promo_percent="20")],
    [row("PRD_a"), row("PRD_a")],
])
def test_malformed_file_is_refused(tmp_path, rows):
    with pytest.raises(DatasetError):
        read_showcase(write(tmp_path, rows))


def test_unreadable_json_is_refused(tmp_path):
    path = tmp_path / "showcase.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(DatasetError, match="illisible"):
        read_showcase(path)


def test_mark_showcase_flags_only_listed_products_and_drops_stale_flags():
    products = [{"_id": "PRD_a"}, {"_id": "PRD_b", "showcase": True}, {"_id": "PRD_c"}]
    entries = [ShowcaseEntry("PRD_a", "A", "books"), ShowcaseEntry("PRD_unknown", "X", "books")]
    assert mark_showcase(products, entries) == 1
    assert products == [{"_id": "PRD_a", "showcase": True}, {"_id": "PRD_b"}, {"_id": "PRD_c"}]
    assert mark_showcase(products, entries) == 1  # idempotent
    assert products == [{"_id": "PRD_a", "showcase": True}, {"_id": "PRD_b"}, {"_id": "PRD_c"}]


def test_promotion_script_covers_only_entries_with_a_percent_for_the_requested_window():
    entries = [ShowcaseEntry("PRD_a", "A", "books", 20), ShowcaseEntry("PRD_b", "B", "books")]
    script = promotion_script(entries, NOW, 14)
    assert script is not None
    items = json.loads(script.split("=", 1)[1].split(";\n", 1)[0])
    assert items == [{"id": "PRD_a", "percent": 20, "starts": int(NOW.timestamp() * 1000),
                      "ends": int((NOW + timedelta(days=14)).timestamp() * 1000)}]
    assert "NumberInt(item.percent)" in script and "sort({_id: 1})" in script
    assert promotion_script([ShowcaseEntry("PRD_b", "B", "books")], NOW, 14) is None


def test_apply_promotions_is_idempotent_and_reports_missing_offers():
    scripts = []

    def run(args, input=None):
        scripts.append(args[-1])
        return subprocess.CompletedProcess(args, 0, '{"promoted": 1, "missing": ["PRD_z"]}\n', "")

    entries = [ShowcaseEntry("PRD_a", "A", "books", 20), ShowcaseEntry("PRD_z", "Z", "books", 30)]
    first = apply_promotions(entries, run=run, now=NOW)
    second = apply_promotions(entries, run=run, now=NOW)
    assert first == second == {"promoted": 1, "missing": ["PRD_z"]}
    assert scripts[0] == scripts[1]  # même fenêtre, mêmes pourcentages : le résultat final est identique
    assert "$set: {promotion" in scripts[0] and "insert" not in scripts[0]


def test_apply_promotions_without_percent_never_calls_mongo():
    def run(args, input=None):
        raise AssertionError("aucun appel attendu")

    assert apply_promotions([ShowcaseEntry("PRD_a", "A", "books")], run=run) == {"promoted": 0, "missing": []}


def test_apply_promotions_refuses_a_zero_day_window_and_surfaces_mongo_failures():
    entries = [ShowcaseEntry("PRD_a", "A", "books", 20)]
    with pytest.raises(DatasetError, match="--days"):
        apply_promotions(entries, days=0)

    def failing(args, input=None):
        return subprocess.CompletedProcess(args, 1, "", "mongo injoignable")

    with pytest.raises(DatasetError, match="MongoDB"):
        apply_promotions(entries, run=failing)
