import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ALERT_FILE = Path("provisioning/alerting/market.yaml")
METRICS = {
    "up",
    "nginx_up",
    "nginx_http_requests_total",
    "market_http_requests_total",
    "market_http_request_duration_seconds_bucket",
    "market_http_requests_in_flight",
    "market_circuit_breaker_state",
    "market_retry_attempts_total",
    "market_bulkhead_rejections_total",
    "market_saga_orders_total",
    "market_saga_compensations_total",
    "market_spark_processed_offset",
    "market_spark_input_rows_per_second",
    "market_spark_processed_rows_per_second",
    "market_spark_batch_duration_seconds",
    "market_spark_kafka_lag_records",
    "market_spark_last_batch_timestamp_seconds",
    "market_spark_malformed_rows_total",
}
LABELS = {
    "service",
    "method",
    "route",
    "status",
    "le",
    "target",
    "job",
    "topic",
    "partition",
    "consumergroup",
    "state",
    "reason",
}
PROMQL_WORDS = {
    "sum",
    "min",
    "max",
    "by",
    "on",
    "bool",
    "or",
    "rate",
    "delta",
    "clamp_min",
    "time",
    "last_over_time",
    "histogram_quantile",
}
STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
IDENTIFIER = re.compile(r"\b[a-zA-Z_][a-zA-Z_0-9]*\b")


def load_dashboards():
    return [json.loads(path.read_bytes()) for path in sorted((ROOT / "dashboards").glob("*.json"))]


def load_rules():
    document = yaml.safe_load((ROOT / ALERT_FILE).read_bytes())
    return [rule for group in document["groups"] for rule in group["rules"]]


def test_generation_reproduces_versioned_files(tmp_path):
    subprocess.run(  # noqa: S603
        [sys.executable, str(ROOT / "build_dashboards.py"), "--output-dir", str(tmp_path)],
        check=True,
    )
    generated = {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    versioned_paths = [*(ROOT / "dashboards").glob("*.json"), *(ROOT / ALERT_FILE.parent).glob("*.yaml")]
    assert generated == {path.relative_to(ROOT): path.read_bytes() for path in versioned_paths}


def test_dashboards_have_unique_uids_and_provisioned_panels():
    dashboards = load_dashboards()
    assert {item["title"] for item in dashboards} >= {"Services", "Kafka et streaming", "Saga et passerelle"}
    uids = [item["uid"] for item in dashboards]
    assert all(uids) and len(uids) == len(set(uids))
    for item in dashboards:
        assert item["panels"], item["title"]
        assert len({panel["id"] for panel in item["panels"]}) == len(item["panels"])
        for panel in item["panels"]:
            assert panel["title"] and panel["description"].endswith(".")
            assert panel["fieldConfig"]["defaults"]["unit"]
            assert panel["datasource"]["uid"] == "prometheus"
            assert panel["targets"]
            for target in panel["targets"]:
                assert target["datasource"]["uid"] == "prometheus"
                assert target["expr"].strip()


def test_promql_uses_balanced_delimiters_and_contract_labels_and_metrics():
    queries = [target["expr"] for item in load_dashboards() for panel in item["panels"] for target in panel["targets"]]
    queries += [step["model"]["expr"] for rule in load_rules() for step in rule["data"] if "expr" in step["model"]]
    for query in queries:
        code = STRING.sub('""', query)
        stack = []
        pairs = {")": "(", "}": "{", "]": "["}
        for char in code:
            if char in pairs.values():
                stack.append(char)
            elif char in pairs:
                assert stack and stack.pop() == pairs[char], query
        assert not stack, query

        labels = set(re.findall(r'\b(\w+)\s*(?:!?=~?|!~)\s*""', code))
        for grouping in re.findall(r"\b(?:by|without|on|ignoring)\s*\(([^()]*)\)", code):
            labels.update(IDENTIFIER.findall(grouping))
        assert labels <= LABELS, f"Étiquettes hors contrat dans {query}: {labels - LABELS}"

        identifiers = set(IDENTIFIER.findall(code)) - labels - PROMQL_WORDS
        assert identifiers, query
        unknown = {name for name in identifiers - METRICS if not name.startswith(("kafka_", "otelcol_"))}
        assert not unknown, f"Métriques hors contrat dans {query}: {unknown}"


def test_five_alerts_cover_expected_conditions():
    expected = {
        "market-service-injoignable": ("30s", "max by (job) (up == bool 0)"),
        "market-disjoncteur-ouvert": ("10s", "market_circuit_breaker_state == bool 1"),
        "market-retard-spark": (
            "1m",
            "(kafka_topic_partition_current_offset - on(topic,partition) "
            "last_over_time(market_spark_processed_offset[1h])) > bool 1000",
        ),
        "market-latence-http": (
            "2m",
            "histogram_quantile(0.95, sum by (service, le) "
            "(rate(market_http_request_duration_seconds_bucket"
            '{route!="/v1/dashboard/stream"}[300s]))) > bool 1',
        ),
        "market-nginx-arrete": ("0s", "nginx_up == bool 0"),
    }
    rules = load_rules()
    assert len(rules) == len(expected)
    assert {rule["uid"] for rule in rules} == expected.keys()
    for rule in rules:
        query = next(step for step in rule["data"] if step["refId"] == "A")
        condition = next(step for step in rule["data"] if step["refId"] == rule["condition"])
        assert (rule["for"], query["model"]["expr"]) == expected[rule["uid"]]
        assert query["datasourceUid"] == "prometheus" and query["model"]["instant"]
        assert condition["model"]["expression"] == query["refId"]
        assert condition["model"]["conditions"][0]["evaluator"] == {"type": "gt", "params": [0]}
        assert "hypothèse" in rule["annotations"]["summary"]
