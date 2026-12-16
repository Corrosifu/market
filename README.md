# Market

Plateforme data e-commerce : une marketplace avec livraison (statuts d'expédition, répartition par hub, capacité des hubs), construite en microservices avec un lakehouse et un traitement temps réel.

Projet final d'équipe, Mastère Spécialisé Data et Generative AI Engineering (EFREI), rendu le 17 décembre 2026.

## État d'avancement

Livré (étapes S0 et S1) : pile locale (PostgreSQL avec un schéma et un rôle par service, MongoDB, Kafka, NGINX), service `auth` (JWT RS256 publié en JWKS, limitation des tentatives par e-mail), passerelle NGINX qui vérifie le jeton par `auth_request`, service `catalog` (MongoDB, JSON Schema par catégorie, REST et GraphQL avec DataLoader).

Livré (étape S2) : commandes, stock et paiement. Le service `order` crée une commande de façon idempotente (en-tête `Idempotency-Key`) et orchestre la Saga : réserver le stock, payer, confirmer ; en cas d'échec, compensation par opérations inverses (libération du stock), et une commande dont l'issue n'est pas établie reste `PENDING` jusqu'à sa reprise (sans délai maximal garanti tant que le paiement reste injoignable). Le service `inventory` réserve le stock par une instruction SQL conditionnelle, sous `CHECK (available >= 0)` : pas de survente, même en concurrence. Le service `payment` est un bouchon idempotent, avec échec simulable en local. Les appels sortants passent par `market_common.resilience` (délai, retry sur les seuls appels idempotents, circuit breaker, bulkhead). Les événements `OrderConfirmed` et `OrderCancelled` partent vers Kafka par une outbox écrite dans la même transaction que le statut ; livraison au moins une fois, les consommateurs dédupliquent par `event_id`. Le prix unitaire est encore fixe (**hypothèse** temporaire).

Livré (étape S3) : livraison. Pour une commande payée, la Saga d'`order` crée une expédition par vendeur (étape « expéditions ») avant de la passer à `CONFIRMED`. Le service `delivery` contrôle les statuts (CREATED à DELIVERED, plus FAILED_ATTEMPT et RETURNED ; une transition invalide est refusée : 409 sur l'API, enregistrée comme refusée quand elle arrive par Kafka) et affecte un hub par une seule instruction SQL conditionnelle, sous `CHECK (occupied <= capacity)` : pas de dépassement de capacité, même en concurrence. L'occupation d'un hub compte les places tenues par les expéditions en cours, distinctes de la présence physique des colis (**hypothèse** de modèle, `docs/adr/0002-occupation-des-hubs.md`). Les événements de suivi arrivent par Kafka (`shipments.events`, contrat `ShipmentStatusChanged.v1`) : livraison au moins une fois, chaque `event_id` n'est appliqué qu'une fois (dédoublonnage dans la même transaction que la transition). Un simulateur de transporteurs publie ces événements, avec doublons, retards et désordre réglables, ou rejoue le flux du jeu de démonstration ; un événement arrivé trop tôt est refusé définitivement (limite assumée, voir l'ADR 0002). L'historique des événements est partitionné par mois ; les index sont justifiés par des plans d'exécution avant et après (`docs/database/`).

Livré (étape S4) : temps réel. Un job Spark Structured Streaming lit `shipments.events` dans Kafka et maintient la présence physique de chaque hub dans le schéma `realtime` de PostgreSQL (entrées ajoutées, sorties soustraites). Les entrées et sorties sont comptées par fenêtres fixes de 5 minutes sur `occurred_at` (l'heure de l'événement, pas celle d'arrivée), avec un watermark de 10 minutes ; fenêtre, watermark et seuil de saturation à 90 % sont des **hypothèses** lues de la configuration. L'état et les offsets sont conservés dans un checkpoint (volume `spark-checkpoints`). Kafka est lu au moins une fois ; le visé « exactly-once » de bout en bout repose sur l'idempotence : l'inscription d'un `event_id` et ses effets en base sont atomiques, donc un rejeu n'alimente les cumuls et les fenêtres qu'avec des identifiants nouveaux. Quand la présence atteint le seuil, le job publie une alerte `HubSaturationAlert.v1` dans `hubs.alerts` (clé : le hub), après validation de la transaction ; une interruption peut la republier, et `delivery` la dédoublonne par son identifiant stable, puis passe le hub à `SATURATED` et détourne les nouvelles affectations. Les événements en retard de plus que le watermark sont écartés ; les lignes mal formées sont comptées à part. Chaque lot écrit ses mesures (débit, durée, messages Kafka restant à lire) dans `realtime.stream_progress`. L'alerte de retard d'expédition n'est pas dans le job Spark : `dashboard-api` la construit (étape S6) à partir de la liste des expéditions en retard fournie par `delivery`. Limites assumées : un hub saturé n'est remis à `OPEN` que par le seed, et la mesure du retard Kafka, la supervision et la démonstration de panne arrivent avec l'observabilité (`data/spark_jobs/streaming/README.md`).

Livré (étape S5) : lakehouse. Des jobs PySpark par lots (`make pipeline`) lisent les événements Kafka et le jeu de démonstration et écrivent des tables Delta sur MinIO (S3) dans quatre zones : `raw` (données brutes, ajout seul), `staging` (typées, dédupliquées, fusionnées par clé), `curated` (`order_lines`) et `consumption` (`hub_daily_stats`, `quality_report`). Des règles de qualité (`data/quality/rules.yaml`) sont appliquées dès staging : les lignes rejetées vont en quarantaine (`staging/_quarantine/<table>`) avec la règle en échec, et le rapport de qualité compte admissions et rejets. L'identifiant client est **pseudonymisé** (HMAC-SHA256 avec `PSEUDONYMIZATION_KEY`, hors dépôt) dès staging ; la zone `raw` contient encore des données personnelles. Les écritures sont rejouables (fusion par clé, offsets Kafka repris). Un catalogue Hive Metastore, facultatif, inscrit les six tables principales comme tables externes Delta, et un dictionnaire de données est généré dans `docs/architecture/data-dictionary.md`. Le déploiement local reste sans haute disponibilité ni TLS, et MinIO est archivé en amont (voir `docs/architecture/lakehouse.md` et `data/README.md`).

Livré (étape S6) : rôles, tableau de bord et interface. Les rôles `admin`, `catalog_manager`, `analyst`, `logistics`, `customer` et `service_account` s'ajoutent aux rôles historiques `client`, `seller` et `ops`, conservés comme alias de `customer`, `catalog_manager` et `logistics` (`docs/adr/0005-modele-de-roles.md`). Le catalogue se lit sans connexion ; la gateway répond 401 à une requête sans jeton valide sur les routes protégées et chaque service exposé décide des droits (403). Un client ne voit que ses commandes et ses expéditions, et seulement un niveau de disponibilité des produits (`available`, `low`, `out_of_stock`), jamais la quantité en stock. Le service `dashboard-api`, en lecture seule, agrège les lectures REST des services et la dernière mesure Spark du schéma `realtime`, calcule l'occupation temps réel des hubs et les alertes (saturation, retard, stock, paiement, pic de commandes), et publie un flux SSE sur `/v1/dashboard/stream` (`docs/adr/0006-sse-fetch-event-source.md`). L'interface React (nom de code phileas) est servie par NGINX sur http://localhost:8080 : un site public (catalogue, panier, suivi de ses commandes) et un espace interne à onglets, visibles selon le rôle. Les montants sont affichés en euros sans conversion, en reprenant les valeurs numériques du jeu de démonstration, qui vient de montants en livres. Dans l'espace interne, les clients sont identifiés par une référence pseudonymisée. L'onglet Observabilité de l'interface se limite à la sonde de disponibilité des services et à la dernière mesure Spark ; le détail est dans Grafana (voir l'étape S7).

Livré (étape S7) : observabilité et démonstration de panne. Les services exposent leurs métriques (`prometheus-client`) à Prometheus, envoient leurs traces par OpenTelemetry à un Collector puis à Jaeger, et écrivent un journal JSON par requête avec le `trace_id`. Trois tableaux de bord Grafana et cinq alertes sont fournis en fichiers (services, Kafka et streaming, Saga et passerelle) ; les seuils d'alerte et l'échantillonnage à 100 % sont des **hypothèses**. Le retard de Spark se calcule même Spark arrêté. Une sauvegarde PostgreSQL et MongoDB est restaurée dans des bases vierges et vérifiée (`docs/ops/sauvegarde-restauration.md`). Limites : le Collector, Prometheus et Jaeger n'ont pas d'authentification (réseau Docker interne, interfaces liées à `127.0.0.1`), Jaeger garde les traces en mémoire, il n'y a pas de notification externe. Détail : `docs/adr/0008-observabilite.md`, `docs/architecture/observabilite.md`, scénario de soutenance dans `docs/demo/scenario.md`, démonstrations en 5 minutes (`docs/demo/soutenance-5min.md`) et par compétence RNCP (`docs/demo/rncp.md`).

## Objectifs de la plateforme

- **Commandes** : création idempotente (en-tête `Idempotency-Key`), Saga orchestrée avec compensation (paiement refusé : la commande est annulée et le stock libéré).
- **Stock** : réservations dans PostgreSQL, contrainte `CHECK (available >= 0)` : pas de survente, même en concurrence.
- **Catalogue** : MongoDB, un JSON Schema par catégorie de produit ; API REST (OpenAPI) et GraphQL.
- **Livraison** : une expédition par vendeur et par commande, statuts contrôlés (transition invalide : 409), affectation d'un hub atomique en SQL.
- **Temps réel** : Kafka et Spark Structured Streaming (fenêtres, watermark, checkpoint) pour détecter la saturation d'un hub et les retards d'expédition.
- **Lakehouse** : MinIO (S3) et Delta Lake, zones raw, staging, curated et consumption, contrôles de qualité, pseudonymisation dès la zone staging.
- **Observabilité** : OpenTelemetry, Prometheus, Grafana.

## Architecture

```
Navigateur (interface React) ──► NGINX (gateway, auth_request) ──► auth · catalog · order · inventory · payment · delivery · dashboard-api
                                                                          │            │
                                                             PostgreSQL (un schéma    MongoDB
                                                             et un rôle par service)  (catalogue)

simulateur de transporteurs (ou rejeu du jeu) ──► Kafka shipments.events ──► delivery (statuts) et Spark Structured Streaming
Spark Structured Streaming ──► PostgreSQL (schéma realtime) + alertes hubs.alerts (Kafka) ──► delivery
order ── outbox ──► Kafka orders.events ──► jobs par lots
Kafka + jeu de démonstration ──► jobs Spark par lots (make pipeline) ──► Delta sur MinIO (raw, staging, curated, consumption) ──► Hive Metastore (catalogue)
dashboard-api ──► lit les services en REST et le schéma realtime de PostgreSQL ──► flux SSE vers l'interface (via la gateway)
```

L'interface ne parle qu'à la gateway. `dashboard-api` ne lit pas les tables Delta.

`make ha-check` démontre la tolérance à la panne d'une instance des services applicatifs (deux instances derrière la gateway) ; les bases, le broker et le stockage objet restent en instance unique ([décision](docs/adr/0018-haute-disponibilite.md)).

Le détail des choix techniques et des limites assumées se trouve dans `docs/architecture/`. Les décisions d'architecture sont dans `docs/adr/`.

## Démarrer

Prérequis : Docker et Docker Compose, Python 3.12, uv, Make.

```bash
cp .env.example .env     # puis adapter localement (PSEUDONYMIZATION_KEY et mots de passe : voir ci-dessous, avant make up) ; le vrai .env n'est jamais versionné
# clés JWT locales, ignorées par Git (une fois) :
mkdir -p infra/secrets
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out infra/secrets/jwt_private.pem
openssl pkey -in infra/secrets/jwt_private.pem -pubout -out infra/secrets/jwt_public.pem
make up                  # profils core et stream : bases, Kafka, services, NGINX et calcul temps réel Spark
make seed                # rétablit les comptes, produits, stocks et hubs de départ (pile démarrée)
make demo-orders         # passe 40 commandes de démonstration variées via la gateway locale (COUNT=… pour changer)
make demo-traffic        # trafic continu pour une démonstration, jusqu'à Ctrl+C (ORDERS=0 coupe les commandes)
make down
```

Tests : `make test` lance les tests unitaires et d'intégration hors pile. Les tests Spark (jobs par lots et streaming) ont besoin de Linux : sous Windows, ils échouent au démarrage de Spark (`HADOOP_HOME` introuvable). Les lancer sous WSL ou dans un conteneur ; la CI les exécute sous Linux.

Dans `.env`, avant le premier `make up` :

- `PSEUDONYMIZATION_KEY` : au moins 32 caractères, sans le préfixe `change-me` ; sinon `dashboard-api` refuse de démarrer. Génération : `python3 -c 'import secrets; print(secrets.token_hex(32))'`.
- Les mots de passe des comptes de démonstration, à choisir localement : `DEMO_ADMIN_PASSWORD`, `DEMO_CATALOG_MANAGER_PASSWORD`, `DEMO_ANALYST_PASSWORD`, `DEMO_LOGISTICS_PASSWORD`, `DEMO_CUSTOMER_PASSWORD`. Aucune valeur n'est versionnée.
- Le rôle de lecture `dashboard_svc` n'est créé que sur un volume PostgreSQL neuf, si `DASHBOARD_DB_PASSWORD` est renseigné. Pour un volume créé plus tôt, `docker compose down -v` puis `make up` le recrée, **en effaçant les données locales de la pile**.

Pour la démonstration complète : `make up-demo`, une seule commande (pile complète avec le profil `obs`, chargement du jeu de démonstration, puis comptes et hubs de départ). `make purge-test-data` supprime, dans le catalogue local seulement, la fiche de test du catalogue interne et affiche ses identifiants ; le stock associé reste dans `inventory`.

L'interface est servie sur http://localhost:8080 : le catalogue se consulte sans connexion, et l'espace interne est sur http://localhost:8080/#/interne.

| Compte de démonstration | Rôle | Accès dans l'interface |
|---|---|---|
| `admin@market.test` | `admin` | Tous les onglets, dont Accès et rôles |
| `catalog_manager@market.test` | `catalog_manager` | Vue d'ensemble et Catalogue |
| `analyst@market.test` | `analyst` | Tous les onglets sauf Accès et rôles |
| `logistics@market.test` | `logistics` | Vue d'ensemble, Commandes, Catalogue et Logistique |
| `customer@market.test` | `customer` | Site public, panier et suivi de ses propres commandes |

Profils Docker Compose : `core` (services et bases), `stream` (Spark Structured Streaming), `data` (MinIO, jobs par lots, catalogue Hive Metastore ; `make pipeline` les exécute) et `tools` (simulateur de transporteurs, lancé à la demande, par exemple `docker compose run --rm simulator --scenario lifecycle --shipment <id> --seed 42` ; le rejeu du jeu de démonstration passe par `python3 -m data.demo replay`). `make up` démarre `core` et `stream`. Le profil `obs` (Collector OpenTelemetry, Jaeger, Prometheus, Grafana, exportateurs Kafka et NGINX) est démarré par `make up-demo` ; Grafana : http://127.0.0.1:3000 (lecture anonyme ; mot de passe administrateur de démonstration local dans `.env.example`, jamais un vrai secret), Prometheus : http://127.0.0.1:9090, Jaeger : http://127.0.0.1:16686. `make up-demo` démarre `core`, `data`, `stream` et `obs`, puis charge le jeu de démonstration.

## Données de démonstration

Un jeu de données de démonstration est publié à part, comme asset de la release `dataset-v3` de ce dépôt (43,8 Mo, SHA-256 `f7c08623b9987bcf8f017daf6d3b0a25bc5131dbc9db6c655854724afef205fc`) ; aucune donnée n'est versionnée. `make fetch-data` le télécharge et refuse toute archive dont l'empreinte diffère ; `make load-demo PROFILE=ci` (environ 300 commandes, leurs produits, offres et vendeurs) ou `PROFILE=demo` (paquet entier) charge le catalogue dans MongoDB, puis les commandes, lignes, paiements, stocks, réservations et mouvements, ainsi que les hubs, colis et événements de livraison, dans PostgreSQL, pile démarrée ; `make up-demo` démarre la pile et charge le profil `demo`. Python 3.11 ou plus est requis sur le poste. Les commandes et les livraisons du jeu sont importées dans leur état final, sans passer par la Saga ni publier d'événement (décision documentée dans `docs/adr/0001-jeu-de-donnees-de-demonstration.md`). Après le chargement `demo`, `python3 -m data.demo replay` rejoue le flux bruité des événements de livraison (doublons, retards) vers Kafka à travers le simulateur ; les événements déjà appliqués sont reconnus par leur `event_id` et les statuts ne changent pas. Le détail, les durées mesurées et les hypothèses de dates sont dans `data/demo/README.md`.

- **Source réelle** : *Online Retail II*, Daqing Chen (2012), UCI Machine Learning Repository, https://doi.org/10.24432/C5CG6D, sous licence CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). Seuls sont réels les regroupements de factures, les noms de produits, les quantités, les prix unitaires et les dates d'origine (conservées dans les colonnes `*_at_source`) de 4 136 commandes d'un grossiste britannique d'articles cadeaux.
- **Adaptation** : le jeu est une version modifiée de cette source (factures de plus de 12 lignes exclues, identifiants clients pseudonymisés, dates décalées, données synthétiques ajoutées). Il n'est ni cautionné ni relu par l'auteur ou par l'UCI.
- **Le reste est synthétique ou dérivé par heuristique**, et marqué comme tel sur chaque ligne (`provenance_kind`) : vendeurs, offres, stock, paiements, hubs, colis, événements de livraison, 12 000 commandes supplémentaires, 15 des 26 catégories de produits ; les 11 autres catégories sont déduites des noms réels par des règles de mots-clés.
- Les identifiants des clients réels sont **pseudonymisés**, pas anonymes ; les courriels et adresses sont fictifs. Les dates sont décalées vers 2026, les dates d'origine étant conservées dans des colonnes `*_at_source` ; la devise est la livre sterling.
- Le chargement est séparé des données de départ (`make seed`) : relancé, il ne crée aucun doublon ; il est conçu pour ne pas modifier les comptes, produits et stocks de test : il ne remplace que les lignes marquées par `provenance_kind`, que les données de départ et les commandes passées par l'API n'ont pas.

## Organisation du dépôt

| Dossier | Contenu |
|---|---|
| `contracts/` | contrats écrits d'abord : OpenAPI et schémas d'événements |
| `services/` | un dossier par microservice : `auth`, `catalog`, `order`, `inventory`, `payment`, `delivery`, `dashboard_api` |
| `libs/market_common/` | code partagé : résilience (timeout, retry, circuit breaker, bulkhead), journaux, traces |
| `data/` | jobs Spark (streaming et batch), contrôles de qualité, lakehouse |
| `simulator/` | simulateur de transporteurs |
| `gateway/` | configuration NGINX |
| `infra/` | Docker Compose, initialisation PostgreSQL, Prometheus, Grafana, OpenTelemetry |
| `frontend/` | interface React (TypeScript) |
| `tests/` | tests d'intégration et de charge |
| `docs/` | architecture, ADR, notes de démonstration |
| `docker-compose.yml`, `.env.example` | démarrage en une commande ; variables à remplir |

## Qualité et sécurité

- Aucun secret dans le dépôt : seules des valeurs factices dans `.env.example`, contrôle `gitleaks` en CI.
- Intégration continue à chaque commit : lint (`ruff`), tests, recherche de secrets.
- Authentification JWT (RS256, clés publiées en JWKS) vérifiée par la gateway.
- Les données personnelles sont **pseudonymisées**, pas anonymisées : le lien avec la personne reste possible avec la clé.

## Hypothèses à valider

Ces valeurs sont lues de la configuration et restent des hypothèses de travail : seuil de saturation d'un hub à 90 %, fenêtre d'agrégation de 5 minutes, watermark de 10 minutes. Les paramètres des alertes du tableau de bord (étape S6) sont aussi des **hypothèses**. Réglables par la configuration : retard d'une expédition à 120 minutes, tension du stock à 15 unités, stock critique à 5 unités, alerte de paiement à 10 % d'échecs, pic de commandes à deux fois (×2) la moyenne des heures précédentes. Le stock faible côté client (5 unités, `LOW_STOCK_THRESHOLD`) est lu de la configuration du catalogue et transmis par Docker Compose. La fenêtre et le minimum de commandes de l'alerte de paiement, et la fenêtre du pic de commandes, sont aussi lus de la configuration (variables `ORDER_SUMMARY_*`).

## Tests

```bash
make lint
make test        # tests qui ne demandent pas la pile démarrée (ceux du catalogue démarrent un MongoDB jetable : Docker requis)
```
