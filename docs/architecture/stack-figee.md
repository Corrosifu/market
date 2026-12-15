# Stack figée (synthèse)

Ce fichier résume les choix retenus ; les alternatives étudiées et leurs conséquences sont détaillées dans les ADR (`docs/adr/`).

| Domaine | Choix | Plan B |
|---|---|---|
| Langage | Python 3.12 (backend, données) ; TypeScript pour l'interface seulement | — |
| API | FastAPI, Strawberry (GraphQL, DataLoader) | — |
| Transactionnel | PostgreSQL, un schéma et un rôle par service, SQLAlchemy 2 async, Alembic | [ADR 0020](../adr/0020-postgresql-et-mongodb.md) |
| NoSQL | MongoDB, JSON Schema par catégorie | [ADR 0020](../adr/0020-postgresql-et-mongodb.md) |
| Lakehouse | MinIO + Delta Lake + Hive Metastore, quatre zones | SeaweedFS ou Garage |
| Bus | Kafka KRaft, un broker | — |
| Streaming | Spark Structured Streaming (`foreachBatch`, upsert idempotent) | — |
| Gateway | NGINX avec `auth_request` et hébergement du build Vite | Traefik |
| Authentification | service auth, JWT RS256, JWKS | Keycloak |
| Résilience | `libs/market_common` : httpx, tenacity, breaker, bulkhead | — |
| Saga | orchestrée par `order`, outbox avec relais, `Idempotency-Key`, `processed_events` | Debezium (écarté : mémoire) |
| Observabilité | OpenTelemetry, Prometheus, Grafana ; Jaeger optionnel | — |
| Qualité des données | règles PySpark, Delta CHECK, quarantaine, Hive Metastore + dictionnaire généré | OpenMetadata (écarté : mémoire) |
| Interface | React (Vite, TypeScript) + `dashboard-api`, SSE par `fetch-event-source` | — |
| Déploiement et CI | Docker Compose à profils, uv, GitHub Actions, SonarQube Cloud | profil `quality` en local |

## Site public et espace interne

L'image de la gateway construit le frontend avec Node.js, puis NGINX sert les fichiers produits. Les ressources versionnées de `/assets/` sont mises en cache pour un an. NGINX renvoie `index.html` sans mise en cache pour les routes de l'application. L'interface et les API partagent une origine et la politique CSP n'autorise que les ressources locales, avec les URL `data:` pour les images.

Le catalogue accepte les lectures publiques. NGINX vérifie les jetons sur les routes privées et applique des limites par IP aux requêtes authentifiées et aux connexions SSE. Les services contrôlent les droits par rôle. Le navigateur conserve le JWT en mémoire et s'appuie sur le rôle pour verrouiller les onglets de l'espace interne. Le service `dashboard-api` agrège les données des services et lit les mesures du schéma PostgreSQL `realtime`. NGINX relaie son flux SSE sans mise en tampon. Voir les [décisions sur les rôles](../adr/0005-modele-de-roles.md) et [sur le flux SSE](../adr/0006-sse-fetch-event-source.md).

Les photos du catalogue sont chargées dans le compartiment MinIO `product-images` en profil `data`. Les documents MongoDB conservent leurs clés et dimensions. REST et GraphQL renvoient des chemins relatifs `/images/<clé>.webp`, servis par la gateway sur la route `/images/`, en lecture seule vers ce seul compartiment. La politique de lecture anonyme s'applique aux seuls objets de ce compartiment. Voir l'[ADR sur les photos des produits](../adr/0007-images-produits-minio.md).

## Haute disponibilité : ce qui est démontré et ce qui ne l'est pas
- Démontré : deux instances de chacun des six services applicatifs, la gateway répartit les requêtes et le site répond quand une instance est arrêtée (`make ha-check`, [ADR 0018](../adr/0018-haute-disponibilite.md)).
- Instance unique, assumée : PostgreSQL, MongoDB, Kafka (un broker), MinIO, NGINX, Spark, Hive Metastore, Prometheus, Grafana, et une seule machine.
- Non démontré : une commande complète pendant l'arrêt d'une instance ; la perte d'un composant d'infrastructure.
- Cible de production décrite, non réalisée : trois brokers Kafka, réplique PostgreSQL avec bascule, ensemble de réplication MongoDB, MinIO distribué, Kubernetes.

## Protocoles d'API
- REST (OpenAPI) pour les services, GraphQL pour le catalogue, Kafka pour les événements. gRPC est écarté : le navigateur ne le parle pas sans passerelle et aucune mesure n'en montre le besoin entre services ([ADR 0019](../adr/0019-grpc-ecarte.md)).

## Points à valider ou susceptibles de changer
- Seuil de saturation 85 %, fenêtre 5 minutes, watermark 10 minutes : hypothèses.
- Limite de lignes de l'offre gratuite de SonarQube Cloud : à revérifier.
- Versions épinglées ensemble dans `infra/versions.env` (S0) : Python 3.12, Java 17, Spark 3.5.8, Delta 3.3.2, connecteurs Kafka et S3, images. MinIO est figé sur la dernière release publiée (`RELEASE.2025-10-15T17-29-55Z`) ; la disponibilité de l'image reste à vérifier avant S5 (plan B : SeaweedFS ou Garage).
