import json

from market_batch.staging.quality import first_failure, load_rules
from pyspark.sql import SparkSession

from data.spark_jobs.batch.tests.conftest import spark as spark


def test_each_rule_accepts_its_valid_examples_and_rejects_its_invalid_ones(spark: SparkSession) -> None:
    rules = load_rules()
    assert len(rules) >= 5
    for rule in rules:
        valid = rule.examples["valid"]
        invalid = rule.examples["invalid"]
        assert valid and invalid, rule.name
        fixtures = [
            json.dumps({**example, "_expected_valid": expected})
            for examples, expected in ((valid, True), (invalid, False))
            for example in examples
        ]
        incoming = spark.read.json(spark.sparkContext.parallelize(fixtures))
        evaluated = incoming.select("_expected_valid", first_failure([rule]).alias("rule"))
        assert all(row.rule == (None if row._expected_valid else rule.name) for row in evaluated.collect()), rule.name
