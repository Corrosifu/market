# Les six onglets de l'interface interne : source de chaque écran et état réel

Relevé le 2026-12-16 dans `frontend/src/internal/index.tsx`, `frontend/src/internal/api.ts` et `services/dashboard_api/`. Attention : l'interface interne compte **six** onglets (et non cinq). Le dossier technique doit dire six. Il est lu par les rôles internes ; le client n'y a pas accès (`role !== "customer"`).

| Onglet | Rôles autorisés (front) | Endpoint appelé | Source de la donnée côté `dashboard-api` | État |
|---|---|---|---|---|
| Vue d'ensemble | admin, catalog_manager, analyst, logistics | `GET /v1/dashboard/overview`, flux `GET /v1/dashboard/stream` (SSE, sauf catalog_manager) | agrégation de `order` (`/v1/orders/summary`), `delivery` (`/v1/hubs`), `inventory` et du lac temps réel ; flux alimenté par Prometheus | données réelles de la pile ; les commandes et colis sont générés par le simulateur et les jeux synthétiques |
| Commandes | admin, analyst, logistics | `GET /v1/dashboard/orders` (pagination), détail `GET /v1/orders/{id}` et `/v1/orders/{id}/shipments` | service `order` et `delivery` (`/v1/shipments/by-orders`) | réel. Le paiement est **un bouchon** (`services/payment/.../domain/model.py`, échec simulable par en-tête en local) |
| Catalogue | admin, catalog_manager, analyst, logistics | `GET /v1/catalog/products`, `/v1/catalog/categories`, `/v1/catalog/graphql` (recherche d'un produit), stock `GET /v1/dashboard/stock` | MongoDB via `catalog` ; stock PostgreSQL via `inventory` | réel, données synthétiques de démonstration. Écriture réservée aux rôles vendeur et catalogue |
| Logistique | admin, analyst, logistics | `GET /v1/dashboard/hubs`, `GET /v1/dashboard/shipments/delays`, flux SSE | `delivery` (capacité, expéditions en retard) et `realtime.hub_occupancy_window` (fenêtres Spark) | réel pour les hubs et les retards. **Les transporteurs sont simulés** (`simulator/`), les événements de livraison sont synthétiques |
| Observabilité | admin, analyst | `GET /v1/dashboard/services`, `GET /v1/dashboard/metrics`, flux SSE (lag Kafka, débit Spark) | santé des services appelée par `dashboard-api` ; Prometheus (`/api/v1/query`, `query_range`) ; `realtime.stream_progress` | réel. Disjoncteur et bulkhead protègent la lecture de Prometheus |
| Accès et rôles | admin | `GET /v1/dashboard/access`, `GET /v1/auth/users` | service `auth` (jamais les empreintes de mot de passe) | réel. La lecture des rôles est faite avec les rôles du jeton, pas du client |

Lecture seule : `dashboard-api` ne modifie aucune donnée ; l'écriture catalogue passe par le service `catalog`.

À ne pas affirmer : que les données sont celles d'un vrai marché ; les 16 136 commandes, les colis et les événements de transporteur sont synthétiques ou simulés.
