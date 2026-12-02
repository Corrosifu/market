"""Évalue les règles déclarées en conservant le premier motif de rejet."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pyspark.sql import Column
from pyspark.sql import functions as F


@dataclass(frozen=True)
class Rule:
    name: str
    table: str
    expression: str
    examples: dict[str, list[dict[str, object]]]


def load_rules(path: Path = Path("data/quality/rules.yaml")) -> list[Rule]:
    with path.open(encoding="utf-8") as file:
        document = yaml.safe_load(file)
    return [Rule(**entry) for entry in document["rules"]]


def first_failure(rules: Sequence[Rule]) -> Column:
    failures = [F.when(~F.coalesce(F.expr(rule.expression), F.lit(False)), F.lit(rule.name)) for rule in rules]
    return F.coalesce(*failures, F.lit(None).cast("string"))
