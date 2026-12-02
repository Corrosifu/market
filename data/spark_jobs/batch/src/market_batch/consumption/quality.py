"""Rapport des lignes admises et des premiers motifs de rejet de staging."""

from collections import defaultdict

from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from market_batch.curated.delta import read_optional_delta
from market_batch.staging.quality import load_rules


def write_quality_report(spark: SparkSession, staging_root: str, target: str) -> None:
    rules_by_dataset: dict[str, set[str]] = defaultdict(set)
    for rule in load_rules():
        rules_by_dataset[rule.table].add(rule.name)

    metrics = []
    for dataset, rules in rules_by_dataset.items():
        accepted = read_optional_delta(spark, f"{staging_root}/{dataset}")
        rejected = read_optional_delta(spark, f"{staging_root}/_quarantine/{dataset}")
        if accepted is None and rejected is None:
            continue

        admitted = accepted.count() if accepted is not None else 0
        failures = {}
        if rejected is not None:
            counts = rejected.groupBy("rule").count().collect()
            failures = {row.rule: row["count"] for row in counts}

        # Dénominateur commun : lignes admises plus lignes rejetées du jeu. `failed` ne compte que
        # les rejets dont la règle est le premier motif (une ligne n'a qu'un motif en quarantaine).
        checked = admitted + sum(failures.values())
        for name in sorted(rules | failures.keys()):
            metrics.append((dataset, name, checked, failures.get(name, 0)))

    report = spark.createDataFrame(metrics, "dataset string, rule string, checked bigint, failed bigint")
    report.withColumn("run_at", F.current_timestamp()).write.format("delta").mode("overwrite").save(target)
