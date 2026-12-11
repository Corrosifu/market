"""Génère les fichiers de provisioning Grafana de Market."""

import argparse
import json
from pathlib import Path

GRAFANA_ROOT = Path(__file__).resolve().parent
PROMETHEUS = {"type": "prometheus", "uid": "prometheus"}

# Hypothèses de démonstration pour les alertes Grafana.
ALERT_INTERVAL = "10s"
SERVICE_DOWN_DURATION = "30s"
BREAKER_OPEN_DURATION = "10s"
SPARK_LAG_THRESHOLD = 1000
SPARK_LAG_DURATION = "1m"
HTTP_P95_THRESHOLD_SECONDS = 1
HTTP_P95_DURATION = "2m"
NGINX_DOWN_DURATION = "0s"

RATE_WINDOW_SECONDS = 300
RATE_WINDOW = f"{RATE_WINDOW_SECONDS}s"
SPARK_OFFSET_WINDOW = "1h"
HTTP_RATE = f"sum by (service) (rate(market_http_requests_total[{RATE_WINDOW}]))"
HTTP_ERROR_RATE = f'sum by (service) (rate(market_http_requests_total{{status=~"5.."}}[{RATE_WINDOW}]))'
HTTP_P95 = (
    "histogram_quantile(0.95, sum by (service, le) (rate(market_http_request_duration_seconds_bucket"
    f'{{route!="/v1/dashboard/stream"}}[{RATE_WINDOW}])))'
)
SPARK_LAG = (
    "kafka_topic_partition_current_offset - on(topic,partition) "
    f"last_over_time(market_spark_processed_offset[{SPARK_OFFSET_WINDOW}])"
)
SPARK_UP = 'up{job="spark-streaming"}'
SERVICE_UP = 'min by (job) (up{job=~"auth|catalog|order|inventory|payment|delivery|dashboard-api"})'
BREAKER_STATE = "market_circuit_breaker_state"
NGINX_UP = "nginx_up"

UP_STATES = ((0, "Dégradé", "red"), (1, "OK", "green"))
BREAKER_STATES = ((0, "Fermé", "green"), (1, "Ouvert", "red"), (2, "Semi-ouvert", "orange"))


def panel(title, description, unit, expr, legend, *, states=()):
    defaults = {"unit": unit}
    options = {}
    if states:
        defaults.update(
            color={"mode": "thresholds"},
            mappings=[
                {
                    "type": "value",
                    "options": {str(value): {"text": label, "color": color} for value, label, color in states},
                }
            ],
            thresholds={
                "mode": "absolute",
                "steps": [
                    {"value": None if index == 0 else value, "color": color}
                    for index, (value, _, color) in enumerate(states)
                ],
            },
        )
        options = {"colorMode": "background", "graphMode": "none", "textMode": "value_and_name"}
    return {
        "title": title,
        "description": description,
        "type": "stat" if states else "timeseries",
        "datasource": PROMETHEUS,
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": options,
        "targets": [
            {
                "datasource": PROMETHEUS,
                "expr": expr,
                "legendFormat": legend,
                "refId": "A",
                "instant": bool(states),
                "range": not states,
            }
        ],
    }


def dashboard(uid, title, panels):
    for index, item in enumerate(panels):
        item["id"] = index + 1
        item["gridPos"] = {"x": (index % 2) * 12, "y": (index // 2) * 8, "w": 12, "h": 8}
    return {
        "uid": uid,
        "title": title,
        "panels": panels,
        "schemaVersion": 39,
        "refresh": "15s",
        "time": {"from": "now-30m", "to": "now"},
        "timezone": "browser",
    }


def dashboards():
    return (
        dashboard(
            "market-services",
            "Services",
            [
                panel(
                    "Disponibilité des services",
                    "Indique la disponibilité de chaque cible HTTP vue par Prometheus.",
                    "none",
                    SERVICE_UP,
                    "{{job}}",
                    states=UP_STATES,
                ),
                panel(
                    "État des disjoncteurs",
                    "Affiche l’état du disjoncteur de chaque dépendance par service.",
                    "none",
                    BREAKER_STATE,
                    "{{service}} → {{target}}",
                    states=BREAKER_STATES,
                ),
                panel(
                    "Débit des requêtes HTTP",
                    "Affiche le nombre moyen de requêtes par seconde pour chaque service.",
                    "reqps",
                    HTTP_RATE,
                    "{{service}}",
                ),
                panel(
                    "Taux d’erreurs HTTP 5xx",
                    "Calcule la part des réponses 5xx parmi les requêtes de chaque service.",
                    "percentunit",
                    f"({HTTP_ERROR_RATE} or 0 * {HTTP_RATE}) / ({HTTP_RATE} > 0)",
                    "{{service}}",
                ),
                panel(
                    "Latence HTTP au 95e centile",
                    "Estime le 95e centile par service en excluant le flux SSE.",
                    "s",
                    HTTP_P95,
                    "{{service}}",
                ),
                panel(
                    "Requêtes HTTP en cours",
                    "Compte les requêtes en cours de traitement par service.",
                    "short",
                    "sum by (service) (market_http_requests_in_flight)",
                    "{{service}}",
                ),
                panel(
                    "Relances par dépendance",
                    "Affiche le nombre cumulé de relances par service et par dépendance.",
                    "short",
                    "sum by (service, target) (market_retry_attempts_total)",
                    "{{service}} → {{target}}",
                ),
                panel(
                    "Rejets par le bulkhead",
                    "Compte les rejets cumulés par le bulkhead de chaque dépendance.",
                    "short",
                    "sum by (service, target) (market_bulkhead_rejections_total)",
                    "{{service}} → {{target}}",
                ),
            ],
        ),
        dashboard(
            "market-kafka-streaming",
            "Kafka et streaming",
            [
                panel(
                    "Disponibilité de Spark Streaming",
                    "Indique si Prometheus peut interroger le pilote Spark.",
                    "none",
                    SPARK_UP,
                    "{{job}}",
                    states=UP_STATES,
                ),
                panel(
                    "Retard du traitement Spark",
                    "Compare l’offset Kafka au dernier offset traité de chaque partition.",
                    "short",
                    SPARK_LAG,
                    "{{topic}} / {{partition}}",
                ),
                panel(
                    "Débit des messages Kafka",
                    "Estime le nombre de nouveaux messages par seconde pour chaque topic.",
                    "cps",
                    f"sum by (topic) (clamp_min(delta(kafka_topic_partition_current_offset[{RATE_WINDOW}]), 0))"
                    f" / {RATE_WINDOW_SECONDS}",
                    "{{topic}}",
                ),
                panel(
                    "Retard des consommateurs Kafka",
                    "Totalise le retard des consommateurs confluent-kafka par groupe et topic.",
                    "short",
                    "sum by (consumergroup, topic) (kafka_consumergroup_lag)",
                    "{{consumergroup}} / {{topic}}",
                ),
                panel(
                    "Débit d’entrée Spark",
                    "Affiche le nombre de lignes reçues par seconde au dernier lot non vide.",
                    "cps",
                    "market_spark_input_rows_per_second",
                    "Entrée",
                ),
                panel(
                    "Débit de traitement Spark",
                    "Affiche le nombre de lignes traitées par seconde au dernier lot non vide.",
                    "cps",
                    "market_spark_processed_rows_per_second",
                    "Traitement",
                ),
                panel(
                    "Durée du lot Spark",
                    "Mesure le temps d’exécution du dernier lot non vide.",
                    "s",
                    "market_spark_batch_duration_seconds",
                    "Durée",
                ),
                panel(
                    "Âge du dernier lot Spark",
                    "Mesure le temps écoulé depuis le dernier lot non vide.",
                    "s",
                    "time() - (market_spark_last_batch_timestamp_seconds > 0)",
                    "Âge",
                ),
                panel(
                    "Lignes mal formées",
                    "Compte les lignes écartées par Spark depuis le démarrage du pilote.",
                    "short",
                    "market_spark_malformed_rows_total",
                    "Lignes écartées",
                ),
            ],
        ),
        dashboard(
            "market-saga-passerelle",
            "Saga et passerelle",
            [
                panel(
                    "Commandes par état",
                    "Compte les commandes enregistrées par la Saga dans chaque état.",
                    "short",
                    "sum by (state) (market_saga_orders_total)",
                    "{{state}}",
                ),
                panel(
                    "Compensations de la Saga",
                    "Compte les compensations déclenchées pour chaque motif.",
                    "short",
                    "sum by (reason) (market_saga_compensations_total)",
                    "{{reason}}",
                ),
                panel(
                    "Disponibilité de la passerelle",
                    "Indique si l’exportateur NGINX parvient à joindre la passerelle.",
                    "none",
                    NGINX_UP,
                    "NGINX",
                    states=UP_STATES,
                ),
                panel(
                    "Trafic de la passerelle",
                    "Affiche le nombre moyen de requêtes HTTP traitées par NGINX par seconde.",
                    "reqps",
                    f"sum(rate(nginx_http_requests_total[{RATE_WINDOW}]))",
                    "NGINX",
                ),
            ],
        ),
    )


def alert(uid, title, expr, duration, summary):
    # La requête retourne 0 ou 1 pour chaque série, même quand la condition est fausse.
    return {
        "uid": uid,
        "title": title,
        "condition": "B",
        "for": duration,
        "noDataState": "OK",
        "execErrState": "Error",
        "annotations": {"summary": f"{summary} (hypothèse de démonstration)"},
        "data": [
            {
                "refId": "A",
                "datasourceUid": PROMETHEUS["uid"],
                "relativeTimeRange": {"from": 600, "to": 0},
                "model": {"refId": "A", "expr": expr, "instant": True, "range": False},
            },
            {
                "refId": "B",
                "datasourceUid": "__expr__",
                "relativeTimeRange": {"from": 0, "to": 0},
                "model": {
                    "type": "threshold",
                    "refId": "B",
                    "expression": "A",
                    "conditions": [{"evaluator": {"type": "gt", "params": [0]}}],
                },
            },
        ],
    }


def alerting():
    rules = [
        alert(
            "market-service-injoignable",
            "Service injoignable",
            "max by (job) (up == bool 0)",
            SERVICE_DOWN_DURATION,
            f"Une cible du job est injoignable depuis {SERVICE_DOWN_DURATION}",
        ),
        alert(
            "market-disjoncteur-ouvert",
            "Disjoncteur ouvert",
            f"{BREAKER_STATE} == bool 1",
            BREAKER_OPEN_DURATION,
            f"Le disjoncteur est ouvert depuis {BREAKER_OPEN_DURATION}",
        ),
        alert(
            "market-retard-spark",
            "Retard du traitement Spark",
            f"({SPARK_LAG}) > bool {SPARK_LAG_THRESHOLD}",
            SPARK_LAG_DURATION,
            f"Le retard dépasse {SPARK_LAG_THRESHOLD} messages par partition depuis {SPARK_LAG_DURATION}",
        ),
        alert(
            "market-latence-http",
            "Latence HTTP élevée",
            f"{HTTP_P95} > bool {HTTP_P95_THRESHOLD_SECONDS}",
            HTTP_P95_DURATION,
            f"Le p95 hors SSE dépasse {HTTP_P95_THRESHOLD_SECONDS} s depuis {HTTP_P95_DURATION}",
        ),
        alert(
            "market-nginx-arrete",
            "NGINX arrêté",
            f"{NGINX_UP} == bool 0",
            NGINX_DOWN_DURATION,
            "L’exportateur ne joint plus NGINX lors de l’évaluation",
        ),
    ]
    return {
        "apiVersion": 1,
        "groups": [
            {
                "orgId": 1,
                "name": "Observabilité Market",
                "folder": "Market",
                "interval": ALERT_INTERVAL,
                "rules": rules,
            }
        ],
    }


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=GRAFANA_ROOT)
    args = parser.parse_args()
    for item in dashboards():
        write_json(args.output_dir / "dashboards" / f"{item['uid']}.json", item)
    # Grafana accepte la syntaxe JSON dans un fichier de provisioning YAML.
    write_json(args.output_dir / "provisioning" / "alerting" / "market.yaml", alerting())


if __name__ == "__main__":
    main()
