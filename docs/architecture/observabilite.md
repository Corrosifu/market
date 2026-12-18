# Observabilité de Market

`make up-demo` active le profil Compose `obs`. Les services émettent leurs journaux JSON sur la sortie standard. Le champ `trace_id` relie les journaux d’une requête HTTP à sa trace dans Jaeger.

```text
Traces       Services HTTP ──→ Collector OpenTelemetry ──→ Jaeger
Métriques    Services HTTP ───────────────────┐
             Pilote Spark Streaming (:9108) ──┤
             Kafka ──→ kafka-exporter ─────────┼──→ Prometheus ──→ Grafana
             NGINX ──→ exportateur NGINX ──────┤
             Collector OpenTelemetry (:8888) ─┘
```

Les flèches des métriques indiquent le sens des données. Prometheus interroge les points d’accès et Grafana interroge Prometheus. La passerelle renvoie 404 sur `/metrics`. Les services `auth`, `catalog`, `order`, `inventory`, `payment`, `delivery` et `dashboard_api` l’exposent sur leur port interne 8000. Le job Prometheus de `dashboard_api` s’appelle `dashboard-api`.

## Métriques du contrat

| Domaine | Noms et étiquettes |
|---|---|
| HTTP | `market_http_requests_total{service,method,route,status}`, `market_http_request_duration_seconds{service,method,route}` (histogramme), `market_http_requests_in_flight{service}` |
| Résilience | `market_circuit_breaker_state{service,target}`, `market_retry_attempts_total{service,target}`, `market_bulkhead_rejections_total{service,target}` |
| Saga de commande | `market_saga_orders_total{state}`, `market_saga_compensations_total{reason}` |
| Spark Streaming | `market_spark_processed_offset{topic,partition}`, `market_spark_input_rows_per_second`, `market_spark_processed_rows_per_second`, `market_spark_batch_duration_seconds`, `market_spark_kafka_lag_records`, `market_spark_last_batch_timestamp_seconds`, `market_spark_malformed_rows_total` |
| Exportateur Kafka | `kafka_consumergroup_lag`, `kafka_topic_partition_current_offset` |
| Disponibilité et passerelle | `up{job}` (Prometheus), `nginx_up`, `nginx_http_requests_total` |

`route` contient le modèle de route, par exemple `/v1/orders/{id}`, ou `unmatched` si aucune route ne correspond. Un disjoncteur publie une série dès sa création. Les valeurs sont 0 pour fermé, 1 pour ouvert et 2 pour semi-ouvert.

## Tableaux de bord Grafana

- **Services** affiche la disponibilité par job, le débit HTTP, les erreurs 5xx, le 95e centile de latence hors flux SSE, les requêtes en cours, les disjoncteurs, les relances et les rejets quand le nombre d’appels simultanés atteint sa limite.
- **Kafka et streaming** affiche le débit Kafka, le retard des consommateurs Kafka et, pour Spark, sa disponibilité, ses débits, la durée et l’âge du dernier lot non vide et les lignes mal formées. Le retard Spark par partition est calculé avec `kafka_topic_partition_current_offset - on(topic,partition) last_over_time(market_spark_processed_offset[1h])`. Il reste visible après l’arrêt du pilote si Prometheus a déjà collecté un offset pour la partition et que l’échantillon date de moins d’une heure.
- **Saga et passerelle** affiche les commandes par état, les compensations par motif, la disponibilité de NGINX et son débit de requêtes.

## Indicateurs de performance dans l’interface

L’onglet **Observabilité** de l’espace interne affiche les mêmes mesures sans quitter l’application. `GET /v1/dashboard/metrics?window=30m` (fenêtres 15 min, 30 min, 1 h ou 3 h) exécute dans `dashboard-api` des requêtes PromQL fixées dans le code : l’interface ne peut pas envoyer de requête libre à Prometheus. La réponse donne :

- dix indicateurs regroupés en débit, latence et santé du transfert, chacun avec sa valeur sur la dernière minute, son pic sur la fenêtre et, s’il en a un, son objectif ;
- quatre courbes : débit (passerelle, commandes, Kafka), latence p95 (commande, lectures), retard des consommateurs Kafka et débit de Spark ;
- le trafic de la dernière minute par service : cible joignable, requêtes par seconde, p95 et part d’erreurs 5xx.

Les objectifs sont des **hypothèses** de démonstration lues dans la configuration : p95 de 1 s (`OBSERVABILITY_LATENCY_OBJECTIVE_MS`, le seuil de l’alerte de latence), 1 % de réponses 5xx (`OBSERVABILITY_ERROR_OBJECTIVE_PERCENT`) et 1 000 messages de retard (`OBSERVABILITY_KAFKA_LAG_OBJECTIVE`, le seuil de l’alerte Spark). Les autres indicateurs sont suivis sans seuil. Sans le profil `obs`, la réponse indique `available: false` après une seule sonde. Prometheus lit chaque service par son nom Docker : quand un service a deux instances, il en lit une à chaque collecte.

Les règles d’alerte et leurs seuils sont décrits dans la [décision d’observabilité](../adr/0008-observabilite.pdf).

## Journal des refus d'accès

La passerelle écrit sur sa sortie standard une ligne JSON pour chaque réponse 401 ou 403 : date, `status`, utilisateur (`user_id`), rôle, méthode, chemin demandé, adresse de l'appelant et identifiant de requête. Pour un jeton absent ou invalide (401), l'utilisateur et le rôle sont vides, car aucune identité n'a été établie.

```json
{"time":"2026-12-16T08:59:14+00:00","event":"access_denied","status":403,"user_id":"1ae0a243-…","role":"analyst","method":"POST","path":"/v1/catalog/products","remote_addr":"172.24.0.1","request_id":"4e2b025c…"}
```

Pour les lire : `docker compose logs gateway | grep access_denied`. Le journal est celui de la passerelle ; les services ne journalisent pas leurs propres refus. La configuration est dans `gateway/nginx/default.conf` (`log_format refus`).

## Ajouter une métrique

1. Choisir le type selon la mesure. Utiliser un compteur pour un cumul, une jauge pour une valeur qui monte ou descend et un histogramme pour une distribution, par exemple une durée.
2. Déclarer la métrique avec `prometheus-client` dans le service qui produit la mesure. Pour les services FastAPI, passer le registre obtenu par `market_common.telemetry.get_metrics_registry(app)` à la déclaration de la métrique, comme pour les compteurs de la Saga. Utiliser le préfixe `market_`, préciser l’unité dans le nom si nécessaire et conserver les noms existants. Limiter les étiquettes à des valeurs bornées. Garder les URL brutes, identifiants de commande, identifiants de trace et données personnelles hors des étiquettes.
3. Vérifier que la mesure apparaît dans le `/metrics` interne après l’action instrumentée et que Prometheus la trouve par son nom. Une cible déjà collectée fournit la nouvelle métrique à la prochaine collecte.
4. Pour l’afficher, ajouter la requête Prometheus dans `infra/observability/grafana/build_dashboards.py`, puis exécuter `python infra/observability/grafana/build_dashboards.py` depuis la racine du dépôt. Versionner le script avec les fichiers générés. Les tableaux et les règles sont chargés au démarrage de Grafana.

## Sauvegarde

`python scripts/ops/backup_restore_check.py` vérifie la restauration de PostgreSQL et MongoDB dans des bases vierges. La procédure précise le contenu des archives et les vérifications à faire avant une restauration. [Sauvegarde et restauration](../ops/sauvegarde-restauration.md)
