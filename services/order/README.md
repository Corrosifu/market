# Order

Le service lit l'identité dans `X-User-Id` (401 si absent) et le rôle dans `X-User-Role` (403
si les droits sont insuffisants). `POST /v1/orders` demande un rôle de `ORDER_CREATORS`,
une `Idempotency-Key` et un corps `{lines: [{sku, quantity}]}` dont les quantités sont
des entiers strictement positifs et la liste non vide.
Ces en-têtes doivent être écrasés par la passerelle : le service interne fait confiance
au réseau Docker et ne vérifie pas lui-même de JWT.

`GET /v1/orders/{id}` et `GET /v1/orders` renvoient les lignes, le statut, le montant GBP
et la date de création en UTC. Les clients voient leurs commandes et reçoivent 404
pour celles d'un autre client. Les rôles de `INTERNAL_READERS` voient toutes les commandes.
La liste est triée de la plus récente à la plus ancienne et accepte `limit` (de 1 à 50,
20 par défaut) et `offset` (0 par défaut). Un montant historique absent est affiché comme `"0.00"`.

`GET /v1/orders/summary` est réservé à `INTERNAL_READERS`. Le chiffre d'affaires et les
totaux portent sur les commandes confirmées, avec une journée délimitée en UTC. L'histogramme
inclut l'heure UTC en cours et les heures précédentes, y compris les heures vides.
Le taux de refus de paiement compte les commandes marquées `PAYMENT_DECLINED` parmi
toutes les commandes de sa fenêtre et vaut `null` sous le minimum configuré.
La cadence par SKU divise les quantités confirmées par la durée de sa fenêtre,
renvoyée dans `sales_window_hours`.

| Variable | Défaut |
|---|---:|
| `ORDER_SUMMARY_SALES_WINDOW_HOURS` | 6 heures (hypothèse) |
| `ORDER_SUMMARY_PAYMENT_WINDOW_HOURS` | 1 heure (hypothèse) |
| `ORDER_SUMMARY_PAYMENT_MIN_ORDERS` | 5 commandes (hypothèse) |
| `ORDER_SUMMARY_HOURLY_WINDOW_HOURS` | 12 heures (hypothèse) |

## Saga et reprise

Une commande suit réserver → payer → confirmer la réservation → créer les expéditions
→ CONFIRMED. Chaque étape est persistée dans une
transaction courte ; aucune connexion de base n'est conservée pendant un appel HTTP.
La clé d'idempotence « en cours » est commitée avant ces appels : son rejeu répond 409.
Une autre empreinte de corps répond 422 ; la même clé d'un autre client est indépendante.

Le paiement refusé entraîne release puis CANCELLED (201). Si toutes les tentatives ont
échoué avant envoi (ConnectError, DNS compris, circuit ouvert ou bulkhead plein), release
puis CANCELLED répond 503. Une tentative qui a pu atteindre payment (délai, coupure après
envoi, 5xx) conserve PENDING avec 503, même si une tentative ultérieure échoue à se connecter.
Une confirmation ou libération non terminée conserve également PENDING.

Après capture, aucun chemin ne libère le stock et aucun remboursement n'est tenté.
Après confirmation de la réservation, le checkpoint `SHIPPING` est commité avant
l'appel idempotent `POST {DELIVERY_URL}/v1/shipments`. Un seul appel logique est fait
par commande, avec le client et toutes les lignes enrichies de leur vendeur ; les
retries techniques peuvent répéter cet appel, sans créer une deuxième expédition.
Les lignes d'une même SKU gardent leurs quantités d'origine, même si inventory les
a normalisées pour réserver. Le vendeur vient de la réponse de réservation et est
persisté dans `order_lines.seller_id`, dans la transaction du checkpoint `RESERVED`.
La reprise le relit en base, sans re-réserver.

Une panne, un délai ou une 5xx de delivery laisse 503 PENDING à `SHIPPING`, sans
libération, sans rappel de paiement ni nouveau confirm. Une 4xx de delivery est
une incohérence : journal d'erreur et PENDING, sans retry métier ni échec compté par
le circuit. Une réponse 201 inexploitable ne permet pas non plus de confirmer la
commande. Un vendeur absent bloque les expéditions et reste en attente avec un
journal d'erreur ; une correction des métadonnées est alors nécessaire. Le stock
n'est jamais compensé après capture. Le checkpoint `SHIPPING` n'ajoute aucune
migration : le champ d'étape existant est un TEXT sans CHECK fermé.

`DELIVERY_URL` vide est permis seulement en `local` : étape sautée et avertissement
au démarrage, pour les déploiements où delivery n'est pas encore assemblé. Hors
local, l'absence d'URL empêche le démarrage avant tout accès externe. Le contrôle
du vendeur manquant s'applique uniquement lorsque cette étape est active.
Un `confirm` recevant 404 (réservation inconnue, par exemple après `make seed`) ou 409
laisse la commande `PENDING`, avec un avertissement périodique à chaque reprise,
puisque le stock n'est jamais libéré après capture.
Une issue de paiement inconnue est
résolue par un rappel avec la même clé : CAPTURED entraîne confirm puis création des expéditions avant CONFIRMED,
DECLINED entraîne release puis CANCELLED. Après capture et confirmation du stock,
la reprise rejoue seulement la création des expéditions si elle était inachevée. Si payment reste injoignable, le stock reste
réservé et la saga PENDING ; il n'y a **aucun délai maximal garanti** ni remboursement
en S2. Chaque maintien en attente produit un journal d'avertissement.

La reprise tourne dès le démarrage puis périodiquement sur les sagas immobiles depuis
`SAGA_STUCK_SECONDS`. Une réservation au résultat inconnu, sans début de paiement, est
libérée ; une compensation inachevée est rejouée. Les requêtes actives sont exclues de
la reprise ; les autres sagas sont prises par `FOR UPDATE SKIP LOCKED`, avec un propriétaire
vérifié à chaque checkpoint. Le déploiement S2 utilise un seul conteneur et un seul worker.

La première réponse enregistrée est immuable : un rejeu peut donc rester 503 PENDING
après une reprise réussie. Utiliser GET pour l'état courant. Aucun événement terminal
n'est écrit pendant PENDING. La finalisation utilise `UPDATE … WHERE status = 'PENDING'` :
un second passage n'écrit ni nouveau statut ni nouvel événement.

## Persistance et outbox

`orders.orders` est partitionnée par `ordered_at`, mensuellement de janvier 2026 à
décembre 2027, avec partition par défaut. Les identifiants sont TEXT. Commande, lignes,
saga et clé sont créées ensemble. L'intégrité des lignes est contrôlée par cette écriture
applicative : `order_lines` n'a pas `ordered_at` et ne peut donc référencer la clé
composite de la table partitionnée. La lecture ne dépend pas d'une saga, ce qui permet
les commandes historiques du jeu de démonstration.

La confirmation et son événement attendent la création réussie des expéditions
lorsque l’étape est active. Statut final, outbox et première réponse sont enregistrés
dans une même transaction ;
un échec de l'outbox annule le changement de statut. Le relais verrouille une ligne par
`FOR UPDATE SKIP LOCKED` et ne la marque publiée qu'après l'accusé du broker. Livraison
au moins une fois : les consommateurs dédupliquent par `event_id`. Le topic `orders.events`
est créé à la volée par le broker.

La construction du producteur Kafka, produce, poll et flush passent par un thread.
Une panne Kafka ne bloque ni le démarrage, ni `/readyz`, ni la prise de commandes ;
les événements attendent dans l'outbox et le relais réessaie. Les types d'événement sont
`OrderConfirmed` et `OrderCancelled`, avec `schema_version=1`, selon les schémas JSON 2020-12
versionnés. Le montant confirmé est une chaîne à deux décimales, jamais un flottant.

## Configuration pour l'assemblage

| Variable | Défaut |
|---|---|
| `ENVIRONMENT` | `local` |
| `POSTGRES_HOST` | `postgres` |
| `POSTGRES_PORT` | `5432` |
| `POSTGRES_DB` | `market` |
| `ORDERS_DB_PASSWORD` | obligatoire, aucun défaut secret ; rôle `orders_svc` |
| `INVENTORY_URL` | `http://inventory:8000` |
| `CATALOG_URL` | `http://catalog:8000` |
| `CATALOG_TIMEOUT_SECONDS` | `1` |
| `PAYMENT_URL` | `http://payment:8000` |
| `DELIVERY_URL` | vide ; permis seulement en `local` |
| `DELIVERY_TIMEOUT_SECONDS` | `1` |
| `KAFKA_BOOTSTRAP_SERVERS` | `kafka:9092,kafka-2:9092,kafka-3:9092` |
| `PAYMENT_TIMEOUT_SECONDS` | `1` |
| `INVENTORY_TIMEOUT_SECONDS` | `1` |
| `RETRY_ATTEMPTS` | `3` |
| `RETRY_BACKOFF_SECONDS` | `0.1`, maximum `0.2` |
| `BREAKER_FAILURE_THRESHOLD` | `3`, au plus `RETRY_ATTEMPTS` |
| `BREAKER_RESET_SECONDS` | `5` |
| `BULKHEAD_MAX_CONCURRENT` | `20`, sans file d'attente |
| `SAGA_STUCK_SECONDS` | `60` |
| `SAGA_RECOVERY_INTERVAL_SECONDS` | `10` |
| `ORDER_STUB_UNIT_PRICE_GBP` | `10.00` |
| `OUTBOX_POLL_SECONDS` | `1` |
| `KAFKA_DELIVERY_TIMEOUT_SECONDS` | `5` |

À la création, Order lit les offres GBP du catalogue en lots de 50 SKU et enregistre le
prix unitaire de chaque ligne. Un SKU absent de la réponse du catalogue est refusé
par un statut 422 (aucune commande, aucun stock réservé, aucun paiement), sauf avec `ENVIRONMENT=local` : le prix
`ORDER_STUB_UNIT_PRICE_GBP` est alors appliqué avec un avertissement, pour les SKU de démonstration semés dans
l'inventaire seulement (`SKU-DEMO-1`, `SKU-DEMO-2`, `SKU-LAST-1`). `POST /v1/orders` accepte jusqu'à 50 lignes. Un SKU de plus
de 64 caractères, avec un espace en bordure, une virgule ou un octet nul est rejeté
avec un statut 422. Un catalogue indisponible renvoie 503 avant la création de
la commande. Le rejeu d'une clé déjà enregistrée utilise la réponse persistée. Le total
doit tenir dans NUMERIC(12,2). Les appels sortants utilisent `market_common.resilience` : retry autour
du circuit autour du délai par tentative, dans un bulkhead sans file ; seules les
pannes techniques sont rejouées et comptées. Une 4xx n’est pas rejouée ni comptée.
Delivery possède son propre délai, son propre circuit et son propre bulkhead ;
son appel est idempotent par commande et vendeur.

`ENVIRONMENT=local` active le transfert de `X-Simulate-Failure: payment` vers payment ;
l'en-tête est ignoré dans les autres environnements. Aucun fichier d'environnement
n'est lu par Settings, aucun secret n'a de valeur par défaut.

## Image et vérification

Construire depuis la racine : `docker build -f services/order/Dockerfile -t market-order:dev .`.
L'image Python 3.12.16 installe les seules dépendances d'exécution avec uv, démarre sous
UID 10001, applique `alembic -c /app/services/order/alembic.ini upgrade head`, puis lance
`uvicorn market_order.main:app --host 0.0.0.0 --port 8000 --workers 1`. Les routes
`/healthz` et `/readyz` vérifient respectivement le processus et PostgreSQL.

Dans la pile, le service est démarré par `make up` (profil `core`) et exposé par NGINX sur
`/v1/orders`. Ne jamais publier le port du service order, y compris pour un essai isolé.
L'identité interne `service_account` donne un accès en lecture à toutes les commandes.

`uv run --frozen python -m pytest services/order/tests/unit -q` utilise des doubles HTTP et Kafka,
des doubles transactionnels et SQLite standard pour les requêtes d'accès. Le test d'issue
inconnue déclenche un vrai délai annulé avant de vérifier la reprise. Les essais conteneur
complètent ces tests avec PostgreSQL et Kafka réels.

Pour les tests d'intégration, renseigner `MARKET_ORDER_TEST_DB_URL` avec l'URL SQLAlchemy
asynchrone (`postgresql+asyncpg://…`) d'une base PostgreSQL jetable et vide. Le compte doit
pouvoir créer et supprimer le schéma `orders`. Depuis la racine du dépôt, lancer
`uv run --frozen python -m pytest services/order/tests/integration -q -rs`. Sans cette
variable, les tests démarrent eux-mêmes un PostgreSQL jetable (`postgres:16.8-alpine`) par testcontainers : Docker est alors requis.

`python -m market_order.openapi` exporte `contracts/openapi/order.json` sans Settings,
base ni Kafka ; un test vérifie la concordance du fichier avec `app.openapi()`.
