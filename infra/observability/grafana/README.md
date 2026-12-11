# Tableaux de bord et alertes Market

Depuis la racine du dépôt, régénérer les tableaux JSON et les règles de provisioning avec Python 3.12.

```sh
python infra/observability/grafana/build_dashboards.py
uv run --frozen python -m pytest infra/observability/grafana/tests
```

Versionner le script et les fichiers générés ensemble. Grafana charge les tableaux de `dashboards/` et les règles de `provisioning/alerting/` au démarrage. Le fournisseur désactive la sauvegarde des tableaux via l’interface. Les tableaux sont consultables sur `http://127.0.0.1:3000` avec le rôle lecteur anonyme.

## Tableaux de bord

- **Services** affiche le débit HTTP, la part de réponses 5xx, le p95 hors flux SSE, les requêtes en cours, la disponibilité par job et les états des disjoncteurs, ainsi que les relances et rejets par dépendance.
- **Kafka et streaming** affiche le débit par topic, le retard des consommateurs confluent-kafka, le retard par partition du traitement Spark, les débits Spark, la durée et l’âge du dernier lot non vide, les lignes mal formées et la disponibilité du pilote.
- **Saga et passerelle** affiche les commandes par état, les compensations par motif, la disponibilité de NGINX via `nginx_up` et le débit des requêtes traitées par la passerelle via `nginx_http_requests_total`.

## Alertes

Chaque seuil est une **hypothèse** de démonstration définie en tête de `build_dashboards.py`. Grafana évalue les règles toutes les 10 secondes. Les durées ci-dessous commencent à la première évaluation positive.

| Alerte | Condition | Durée |
| --- | --- | --- |
| Service injoignable | Au moins une cible Prometheus du job a `up == 0` | 30 s |
| Disjoncteur ouvert | Un disjoncteur est à l’état `1` | 10 s |
| Retard du traitement Spark | Plus de 1 000 messages de retard sur une partition | 1 min |
| Latence HTTP élevée | Le p95 d’un service dépasse 1 s, hors flux SSE `/v1/dashboard/stream` | 2 min |
| NGINX arrêté | L’exportateur NGINX rapporte `nginx_up == 0` | Dès la première évaluation positive |

Les alertes sont visibles uniquement dans Grafana, sans notification externe. Les requêtes sans série sont évaluées en état normal, et les erreurs d’évaluation apparaissent en état d’erreur. Lorsque l’exportateur NGINX est lui-même injoignable, la règle **Service injoignable** surveille son job `gateway`.

Le débit Kafka est estimé par la variation des offsets sur cinq minutes. Le retard Spark soustrait au dernier offset Kafka le dernier offset traité visible par Prometheus sur une heure, pour chaque couple `(topic, partition)`. Le calcul requiert un premier lot non vide et reste disponible après l’arrêt de Spark tant que le dernier échantillon de la partition est dans cette fenêtre. L’âge du lot apparaît dès le premier lot non vide.

Le Collector OTLP fonctionne sans authentification sur le réseau interne Compose. Les limites de la pile de démonstration figurent dans [le README de l’observabilité](../README.md).
