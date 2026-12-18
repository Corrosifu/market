# Market

**Une marketplace avec livraison, construite comme une plateforme de données : microservices, flux d'événements, lakehouse et supervision.**

Market gère le parcours complet d'une commande, du catalogue à la livraison : stock sans survente, paiement, expédition par vendeur, affectation des colis à des hubs de capacité limitée, détection de saturation en temps réel, puis analyse des données dans un lakehouse.

[Fonctionnalités](#fonctionnalités) · [Architecture](#architecture) · [Démarrer](#démarrer) · [Données de démonstration](#données-de-démonstration) · [Documentation](#documentation)

## Fonctionnalités

| Domaine | Ce que fait la plateforme |
|---|---|
| **Commandes** | Création idempotente (en-tête `Idempotency-Key`) et Saga orchestrée : réserver le stock, payer, confirmer. En cas d'échec, les étapes déjà faites sont compensées (stock libéré). |
| **Stock** | Réservation par une instruction SQL conditionnelle sous `CHECK (available >= 0)` : pas de survente, même en concurrence. Un client ne voit qu'un niveau de disponibilité, jamais la quantité. |
| **Catalogue** | MongoDB, un JSON Schema par catégorie de produit, API REST (OpenAPI) et GraphQL avec DataLoader. Lecture sans connexion. |
| **Livraison** | Une expédition par vendeur et par commande, statuts contrôlés (transition invalide : 409), affectation d'un hub atomique sous `CHECK (occupied <= capacity)`. |
| **Temps réel** | Spark Structured Streaming lit les événements de livraison, tient la présence de chaque hub (fenêtres de 5 minutes, watermark de 10 minutes) et publie une alerte quand un hub atteint le seuil de saturation (90 % par défaut). |
| **Lakehouse** | Tables Delta sur MinIO en quatre zones (`raw`, `staging`, `curated`, `consumption`), règles de qualité avec quarantaine des lignes rejetées, pseudonymisation des clients dès `staging`, catalogue Hive Metastore facultatif. |
| **Tableau de bord** | Occupation des hubs, alertes (saturation, retard, stock, paiement, pic de commandes) et flux SSE vers l'interface. |
| **Interface** | Site public (catalogue, panier, suivi de ses commandes) et espace interne à onglets selon le rôle. Nom de code : phileas. |
| **Sécurité** | JWT RS256 publié en JWKS, vérifié par la passerelle (`auth_request`), rôles `admin`, `catalog_manager`, `analyst`, `logistics`, `customer` et `service_account`, décision finale dans chaque service. |
| **Observabilité** | Métriques Prometheus, traces OpenTelemetry vers Jaeger, journaux JSON corrélés par `trace_id`, trois tableaux de bord Grafana et cinq alertes. |
| **Résilience** | Délai, retry sur les seuls appels idempotents, circuit breaker et bulkhead sur les appels entre services ; Kafka en cluster de trois brokers ; deux instances des services applicatifs derrière la passerelle. |

## Architecture

```mermaid
flowchart LR
    UI[Interface React] --> GW[NGINX<br/>passerelle + auth_request]
    GW --> SVC[auth · catalog · order · inventory<br/>payment · delivery · dashboard-api]
    SVC --> PG[(PostgreSQL<br/>un schéma et un rôle par service)]
    SVC --> MG[(MongoDB<br/>catalogue)]
    SIM[Simulateur de transporteurs] --> K{{Kafka<br/>3 brokers}}
    SVC -- outbox --> K
    K --> SP[Spark Structured Streaming]
    SP --> PG
    SP -- hubs.alerts --> K
    K --> BATCH[Jobs Spark par lots]
    BATCH --> LAKE[(Delta sur MinIO<br/>raw · staging · curated · consumption)]
    LAKE --> HIVE[Hive Metastore]
```

L'interface ne parle qu'à la passerelle. `dashboard-api` lit les services en REST et le schéma `realtime` de PostgreSQL ; il ne lit pas les tables Delta. Les événements `orders.events`, `shipments.events` et `hubs.alerts` circulent par Kafka avec une livraison au moins une fois : les consommateurs dédupliquent par `event_id`.

## Démarrer

**Prérequis :** Docker et Docker Compose, Python 3.12, uv, Make.

```bash
cp .env.example .env     # puis adapter localement (voir « Configuration » ci-dessous)

# clés JWT locales, ignorées par Git (une seule fois)
mkdir -p infra/secrets
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out infra/secrets/jwt_private.pem
openssl pkey -in infra/secrets/jwt_private.pem -pubout -out infra/secrets/jwt_public.pem

make up                  # bases, Kafka, services, NGINX et calcul temps réel
make seed                # comptes, produits, stocks et hubs de départ
make demo-orders         # 40 commandes de démonstration via la passerelle (COUNT=… pour changer)
make demo-traffic        # trafic continu jusqu'à Ctrl+C
make down
```

Pour la démonstration complète en une commande, `make up-demo` démarre la pile entière avec la supervision, charge le jeu de démonstration puis rétablit les comptes et les hubs de départ.

L'interface est servie sur <http://localhost:8080> ; l'espace interne est sur <http://localhost:8080/#/interne>.

### Configuration

Avant le premier `make up`, dans `.env` (jamais versionné) :

- `PSEUDONYMIZATION_KEY` : au moins 32 caractères, sans le préfixe `change-me`, sinon `dashboard-api` refuse de démarrer. Génération : `python3 -c 'import secrets; print(secrets.token_hex(32))'`.
- Les mots de passe des comptes de démonstration, à choisir localement : `DEMO_ADMIN_PASSWORD`, `DEMO_CATALOG_MANAGER_PASSWORD`, `DEMO_ANALYST_PASSWORD`, `DEMO_LOGISTICS_PASSWORD`, `DEMO_CUSTOMER_PASSWORD`. Aucune valeur n'est versionnée.
- `DASHBOARD_DB_PASSWORD` : le rôle de lecture `dashboard_svc` n'est créé que sur un volume PostgreSQL neuf. Pour un volume plus ancien, `docker compose down -v` puis `make up` le recrée, **en effaçant les données locales de la pile**.

### Comptes de démonstration

| Compte | Rôle | Accès dans l'interface |
|---|---|---|
| `admin@market.test` | `admin` | Tous les onglets, dont Accès et rôles |
| `catalog_manager@market.test` | `catalog_manager` | Vue d'ensemble et Catalogue |
| `analyst@market.test` | `analyst` | Tous les onglets sauf Accès et rôles |
| `logistics@market.test` | `logistics` | Vue d'ensemble, Commandes, Catalogue et Logistique |
| `customer@market.test` | `customer` | Site public, panier et suivi de ses commandes |

### Profils Docker Compose et ports

| Profil | Contenu | Démarré par |
|---|---|---|
| `core` | Services, bases, Kafka, NGINX | `make up` |
| `stream` | Spark Structured Streaming | `make up` |
| `data` | MinIO, jobs par lots, Hive Metastore (`make pipeline` les exécute) | `make up-demo` |
| `obs` | Collector OpenTelemetry, Jaeger, Prometheus, Grafana, exportateurs Kafka et NGINX | `make up-demo` |
| `tools` | Simulateur de transporteurs, à la demande | `docker compose run --rm simulator --scenario lifecycle --shipment <id> --seed 42` |

| Service | Adresse |
|---|---|
| Interface et passerelle | <http://localhost:8080> |
| Grafana (lecture anonyme) | <http://127.0.0.1:3000> |
| Prometheus | <http://127.0.0.1:9090> |
| Jaeger | <http://127.0.0.1:16686> |

Les interfaces de supervision sont liées à `127.0.0.1` et n'ont pas d'authentification : elles ne sont pas faites pour être exposées.

## Données de démonstration

Le jeu de données (`data/demo/dataset/Market_English_v3.1.zip`, 44,4 Mo) est livré avec le dépôt et aussi publié comme asset de la release `dataset-v3.1`. `make fetch-data` utilise l'archive du dépôt si son SHA-256 correspond au manifeste, sinon il la télécharge.

```bash
make fetch-data                    # télécharge le paquet et refuse toute archive dont l'empreinte diffère
make load-demo PROFILE=ci          # environ 300 commandes, leurs produits, offres et vendeurs
make load-demo PROFILE=demo        # paquet entier (la pile doit être démarrée)
python3 -m data.demo replay        # rejoue le flux bruité des événements de livraison vers Kafka
```

- **Source réelle :** *Online Retail II*, Daqing Chen (2012), UCI Machine Learning Repository, <https://doi.org/10.24432/C5CG6D>, licence [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Seuls sont réels les regroupements de factures, noms de produits, quantités, prix unitaires et dates d'origine de 4 136 commandes d'un grossiste britannique d'articles cadeaux.
- **Adaptation :** le jeu est une version modifiée de cette source, ni cautionnée ni relue par l'auteur ou par l'UCI.
- **Le reste est synthétique** (vendeurs, offres, stocks, paiements, hubs, colis, événements, 12 000 commandes supplémentaires) et marqué comme tel sur chaque ligne (`provenance_kind`).
- Les identifiants des clients réels sont **pseudonymisés**, pas anonymes ; courriels et adresses sont fictifs. Les dates sont décalées vers 2026 et les montants restent en livres sterling.
- Le chargement est séparé des données de départ (`make seed`) et ne crée aucun doublon quand on le relance.

Le détail, les durées mesurées et les hypothèses sont dans `data/demo/README.md`.

## Tests et qualité

```bash
make lint        # ruff
make test        # tests qui ne demandent pas la pile (le catalogue démarre un MongoDB jetable : Docker requis)
make ha-check    # panne d'une instance applicative derrière la passerelle
make kafka-ha-check   # perte du leader d'une partition Kafka, sur la pile démarrée
```

Les tests Spark ont besoin de Linux : sous Windows, ils échouent au démarrage de Spark (`HADOOP_HOME` introuvable). Les lancer sous WSL ou dans un conteneur.

- Aucun secret dans le dépôt : valeurs factices dans `.env.example`, contrôle `gitleaks` en CI.
- Intégration continue : lint, tests, recherche de secrets.
- Les données personnelles sont **pseudonymisées**, pas anonymisées : le lien avec la personne reste possible avec la clé.

## Organisation du dépôt

| Dossier | Contenu |
|---|---|
| `contracts/` | OpenAPI et schémas d'événements, écrits avant le code |
| `services/` | Un dossier par microservice : `auth`, `catalog`, `order`, `inventory`, `payment`, `delivery`, `dashboard_api` |
| `libs/market_common/` | Code partagé : résilience, journaux, traces |
| `data/` | Jobs Spark (streaming et par lots), règles de qualité, lakehouse, chargeur du jeu de démonstration |
| `simulator/` | Simulateur de transporteurs |
| `gateway/` | Configuration NGINX |
| `infra/` | Initialisation PostgreSQL, Prometheus, Grafana, OpenTelemetry |
| `frontend/` | Interface React (TypeScript) |
| `tests/` | Tests d'intégration et de charge |
| `docs/` | Architecture, décisions, mesures et preuves |
| `docker-compose.yml`, `.env.example` | Démarrage en une commande, variables à remplir |

## Documentation

- **Décisions d'architecture :** [`docs/adr/`](docs/adr/), une décision par fichier PDF.
- **Architecture :** [`docs/architecture/`](docs/architecture/) : lakehouse, dictionnaire de données, observabilité, catalogue de données.
- **Base de données :** [`docs/database/`](docs/database/) : plans d'exécution avant et après les index.
- **Exploitation :** [`docs/ops/sauvegarde-restauration.md`](docs/ops/sauvegarde-restauration.md), [`docs/performance/mesures.md`](docs/performance/mesures.md).
- **Preuves :** [`docs/preuves/`](docs/preuves/) : sorties brutes et notes de chaque essai, avec leurs limites.

## Limites assumées

- Pile locale sur un seul hôte : les trois brokers Kafka partagent la même machine, et les bases et le stockage objet restent en instance unique ([décision](docs/adr/0018-haute-disponibilite.pdf)).
- Pas de TLS ni d'authentification sur les interfaces de supervision ; Jaeger garde les traces en mémoire ; pas de notification externe des alertes.
- Seuils, fenêtres et paramètres d'alerte (saturation à 90 %, fenêtre de 5 minutes, watermark de 10 minutes, retard d'expédition à 120 minutes, stock critique à 5 unités, alerte de paiement à 10 % d'échecs, pic de commandes à deux fois la moyenne) sont des **hypothèses de travail**, lues de la configuration.
- Un hub saturé repasse à `OPEN` quand une libération ramène l'occupation sous le ratio de réouverture, ou par `make seed`.
