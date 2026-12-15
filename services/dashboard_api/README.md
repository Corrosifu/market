# Service `dashboard_api`

Le service agrège les lectures REST internes de commandes, de livraison, d'inventaire et de catalogue.
L'onglet Observabilité lit aussi ses indicateurs de performance dans Prometheus (`GET /v1/dashboard/metrics`, voir `docs/architecture/observabilite.md`). Il sonde le `/readyz` de ces services et d'Auth. Il lit la dernière mesure Spark dans
`realtime.stream_progress`. Le contrat est exporté par `uv run --frozen --no-env-file python -m market_dashboard_api.openapi`.

## Configuration et démarrage

Le profil `core` déploie le service sur le réseau interne. La passerelle authentifie les appels et transmet
l'identité. Le service vérifie le rôle sur chaque route. `PSEUDONYMIZATION_KEY` doit correspondre à la clé S5.
Le démarrage exige au moins 32 caractères et refuse le préfixe `change-me`. Les erreurs de validation
masquent la valeur. Le service utilise son compte de service pour lire `customer_id` dans Commandes et
calculer `customer_ref`. Une réponse dépourvue de cet identifiant donne un 503.

Le script `infra/postgres/init/04-dashboard.sh` crée le compte `dashboard_svc` si
`DASHBOARD_DB_PASSWORD` est renseigné. Les scripts d'initialisation s'exécutent uniquement sur un volume
PostgreSQL neuf. Sur un volume existant, un administrateur applique le script une fois avec le mot de passe
injecté dans son environnement et les paramètres PostgreSQL du déploiement. Le compte peut lire
`realtime.stream_progress` et `realtime.hub_occupancy_window`. Sans mot de passe, les mesures Spark sont
nulles et la sonde `/readyz` signale l'indisponibilité de PostgreSQL. `/healthz` vérifie la vivacité.

| Variable | Défaut |
|---|---:|
| `HUB_SATURATION_THRESHOLD` (fraction de la capacité) | 0,90 (hypothèse, soit 90 %) |
| `HUB_WINDOW_MINUTES` | 5 minutes (comme dans Spark) |
| `HUB_WATERMARK_MINUTES` | 10 minutes (comme dans Spark) |
| `SHIPMENT_DELAY_MINUTES` | 120 minutes (hypothèse) |
| `STOCK_TENSION_THRESHOLD` | 15 unités (hypothèse) |
| `STOCK_CRITICAL_THRESHOLD` | 5 unités (hypothèse) |
| `PAYMENT_FAILURE_ALERT_PERCENT` | 10 % (hypothèse) |
| `ORDER_SPIKE_FACTOR` | 2 (hypothèse, soit ×2) |
| `DASHBOARD_POLL_SECONDS` | 5 |
| `DASHBOARD_INVENTORY_POLL_SECONDS` | 5 |
| `DASHBOARD_SSE_INTERVAL_SECONDS` | 1 |
| `DASHBOARD_SSE_MAX_SECONDS` (durée maximale d'une connexion SSE) | 600 secondes |
| `DASHBOARD_STALE_AFTER_SECONDS` | 15 |

Le résumé de Commandes fournit les hypothèses partagées avec le dashboard.
`ORDER_SUMMARY_SALES_WINDOW_HOURS` (6 heures, hypothèse) est renvoyée dans `sales_window_hours`.
`ORDER_SUMMARY_PAYMENT_WINDOW_HOURS` (1 heure, hypothèse) et `ORDER_SUMMARY_PAYMENT_MIN_ORDERS`
(5 commandes, hypothèse) déterminent le taux utilisé par l'alerte de paiement.
`ORDER_SUMMARY_HOURLY_WINDOW_HOURS` (12 heures, hypothèse) règle l'histogramme utilisé pour le pic.
Ces variables se configurent sur le service Commandes.

Le résumé renvoie tous les produits en tension, par rupture estimée croissante.
`hours_to_stockout` divise le stock disponible par la cadence des ventes.
Les produits sans vente ont une estimation `null` et suivent les produits vendus.
Le stock croissant départage les estimations identiques et classe les produits sans vente.
L'interface affiche les 10 premières lignes et permet de déplier la liste avec « Tout afficher ».

Le flux et les routes partagent les lectures périodiques. Vues d'ensemble et commandes récentes consultent
le service Commandes à la demande. Le cache d'inventaire est rafraîchi par pages de 100 et conserve le dernier
résultat complet pendant une panne de l'inventaire. Le SKU sert de libellé si le titre manque ou si le
catalogue est indisponible. Le flux SSE se ferme à la durée maximale configurée pour permettre au client
de se reconnecter avec un jeton frais.
`data_age_seconds` suit la plus ancienne lecture réussie parmi le résumé des commandes, les hubs et les retards,
avec un compteur initial au démarrage. `stream.age_seconds` suit l'horodatage de la dernière mesure Spark.
Pour chaque hub, `live` donne la dernière fenêtre Spark et son âge depuis la fin de fenêtre.
Le seuil de fraîcheur `live_stale_after_seconds` est la somme de la fenêtre et du watermark.
La mesure vaut `null` en l'absence de fenêtre ou si la lecture PostgreSQL échoue.
Les champs `held`, `capacity`, `fill_percent` et `status` de `/v1/dashboard/hubs` décrivent les réservations
de Livraison. Le champ `saturated_hubs` de la vue d'ensemble compte les hubs dont le statut de réservation
est `SATURATED`. Ce contrat est figé : un test de bout en bout recalcule ce compteur à partir des statuts.

Les alertes de saturation comparent l'occupation temps réel mesurée par Spark au seuil du dashboard
lorsqu'une mesure existe. En l'absence de mesure Spark, elles utilisent le taux de réservation.
La vue d'ensemble peut donc afficher une alerte de saturation avec `saturated_hubs` à 0.
Si une mesure ancienne dépasse le seuil ou l'atteint, l'alerte porte le suffixe « mesure ancienne ».

Pour une commande confirmée, la vue affiche « Payée » en l'absence d'expédition, puis le statut agrégé de Livraison.
Livraison regroupe les expéditions créées et en préparation sous `PREPARING`. Son statut `FAILED` désigne un
incident de livraison et reste affiché « En transit » dans la liste des commandes.
