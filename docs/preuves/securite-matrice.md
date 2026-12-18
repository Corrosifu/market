# Matrice de sécurité des services : qui a le droit d'appeler quoi

Ce fichier ne contient que des résultats obtenus en lançant pytest dans le dépôt (Windows, `uv run --frozen`,
`PYTHONUTF8=1`). Ce qui n'a pas été exécuté est dit comme tel, dans la dernière section.

## Principe vérifié

Seul le service `auth` vérifie le JWT. Le gateway NGINX appelle `auth_request`, puis pose `X-User-Id` et
`X-User-Role` (les valeurs envoyées par le client sont écrasées). Chaque autre service **fait confiance à ces deux
en-têtes** et applique lui-même ses règles de rôle : 401 si l'identité manque, 403 si le rôle n'est pas autorisé.
Les groupes de rôles viennent de `libs/market_common/market_common/roles.py` (test `libs/market_common/tests/test_roles.py`).

Désormais l'OpenAPI de chaque service déclare ce schéma : `components.securitySchemes.HTTPBearer`
(`type: http`, `scheme: bearer`, description « vérifié par le gateway via auth_request ») et `security:
[{"HTTPBearer": []}]` sur chaque route protégée, comme `contracts/openapi/auth.json`. Les routes publiques n'ont pas
de `security`. La déclaration n'applique rien : le refus vient des gardes de rôle, vérifiées par les tests
ci-dessous (un test de déclaration seul ne prouve aucun comportement).

## Commandes lancées et résultats

| Commande | Résultat |
|---|---|
| `uv run --frozen ruff check` sur `services/*/src` et les six nouveaux fichiers de test | All checks passed |
| `uv run --frozen mypy` sur `services/*/src` (mypy strict du dépôt) et le test du catalogue | Success, 70 fichiers |
| `PYTHONUTF8=1 uv run --frozen pytest -v` sur les 6 nouveaux fichiers et les fichiers existants cités ci-dessous | **363 passed, 0 failed** |
| `uv run --frozen pytest` sur toutes les suites sans Docker des 6 services (hors `integration/`) | 617 passed, 4 failed, 2 errors (voir ci-dessous) |

Les 192 tests ajoutés (catalogue 34, order 21, inventory 31, delivery 66, dashboard 37, payment 3) sont
dans les 363. Les contrats `contracts/openapi/{catalog,order,inventory,delivery,dashboard,payment}.json` ont été
régénérés avec les scripts `openapi.py` existants (payment n'en a pas : même code d'export que les autres) ; les tests
qui comparent le contrat exporté à l'application passent (`test_versioned_contract_matches_the_application`,
`test_committed_openapi_matches_app`, `test_openapi_export_matches_versioned_contract_without_external_services`).

Échecs de la grande exécution, aucun lié à ces changements :

- `services/payment/tests/unit/test_payments.py::test_openapi_matches_versioned_contract` : le test lit le contrat avec
  `read_text()` sans encodage, donc en cp1252 sous Windows (« santé » devient « sant� »). Il passe avec
  `PYTHONUTF8=1` (cas des 363). Le défaut est dans le test existant, non modifié.
- `services/dashboard_api/tests/test_dashboard.py::test_sse_closes_at_configured_deadline` : test de délai, 3 trames au
  lieu d'une pendant l'exécution chargée ; relancé seul trois fois, il passe trois fois.
- `services/delivery/tests/test_auto_assignment_live.py`, `test_preferred_assignment_live.py` (échecs) et
  `test_promise_revision_live.py` (2 erreurs) : essais « live » qui exigent `DELIVERY_TEST_URL` et
  `COMPOSE_PROJECT_NAME` (message vérifié pour le premier, même famille pour les autres).

## Matrice par service

Légende : « nouveau » = écrit pour cette matrice (`test_security_access.py` du service) ; « existant » = déjà présent,
cité sans être dupliqué. Les tests cités sont dans l'exécution des 363, sauf `test_public_availability_...`
(catalogue) et `test_best_sellers.py` (order), qui ont passé dans la grande exécution de 617, et les tests marqués
« live » ou « intégration », non lancés.

### catalog (`/v1/catalog`)

| Route | Cas | Code obtenu | Test |
|---|---|---|---|
| `GET /products`, `/products/{id}`, `/categories`, `/categories/{name}/schema` | anonyme, sans `security` | 200 (public) | `test_public_availability_...` (existant, dans la grande exécution) ; absence de `security` : nouveau `test_openapi_declares_bearer_...` |
| `GET /products?include_archived=true` | anonyme | 403 (REST), `FORBIDDEN` (GraphQL) | existant `test_anonymous_archived_product_reads_are_forbidden` |
| `POST /products` | sans en-têtes ; identité partielle ; rôle `customer`, `ops`, `service_account` | 401 ; 401 ; 403, avant la validation du corps | existant `test_unprivileged_creation_is_refused_before_validation_and_storage` (18 cas) |
| `PATCH`, `DELETE /products/{id}`, `POST .../archive`, `POST .../restore` | sans en-têtes ; rôle `customer` | 401 ; 403 | existant `test_management_routes_require_identity_then_catalog_writer`, `test_patch_authentication_and_role_checks_precede_json_validation` |
| `PUT`, `DELETE /products/{id}/promotion` | sans en-têtes ; `customer` | 401 ; 403 | existant `test_promotion_routes_refuse_with_the_documented_status` (12 cas) |
| les 8 routes protégées ci-dessus + `GET /prices` | rôle `ADMIN`, `Seller`, `visitor`, `anonymous` (casse et inconnus) | 403 (32 cas) | nouveau `test_role_names_are_matched_exactly_on_every_protected_route` |
| `GET /prices` (route compte de service) | sans identité ; identité partielle ; rôle `anonymous`, `customer`, `catalog_manager` | 401 ; 401 ; 403 | existant `test_batch_prices_require_an_internal_identity` |
| `GET /prices` | rôle autorisé (`service_account`) | 200, prix remisé | existant `test_discounted_amount_is_the_same_in_list_detail_and_batch_prices` |
| `POST /graphql`, 4 mutations (`updateProduct`, `archiveProduct`, `restoreProduct`, `deleteProduct`) | anonyme ; `customer` | HTTP 200 avec `UNAUTHENTICATED` ; HTTP 200 avec `FORBIDDEN` | existant `test_management_mutations_report_authentication_and_role_errors` |
| `POST /graphql`, mutations de création et de modification | `catalog_manager` | autorisé (la requête atteint la validation) | existant `test_mutations_report_public_validation_fields` |
| `POST /products/{id}/archive` et mutation GraphQL `archiveProduct` | vendeur B sur le produit du vendeur A | **200 (REST) et succès (GraphQL) : aucun contrôle de propriété** | nouveau `test_a_catalog_writer_can_archive_another_sellers_product_by_rest_and_graphql` (aussi : `customer` reste 403 et ne change rien) |
| OpenAPI | 8 routes protégées avec `security`, 6 publiques sans, GraphQL `security: [{}, {HTTPBearer}]` (facultative : requêtes publiques, mutations protégées), toute route nouvelle non classée fait échouer | passe | nouveau `test_openapi_declares_bearer_on_every_protected_route_and_only_there` |

### order (`/v1/orders`)

| Route | Cas | Code obtenu | Test |
|---|---|---|---|
| `POST /` | sans identité (même JSON illisible) ; rôles `catalog_manager`, `analyst`, `ops`, sans rôle | 401 ; 403, avant la validation des lignes | existant `test_missing_key_is_400_and_missing_identity_is_401`, `test_order_creation_checks_identity_and_role_even_for_malformed_json`, `test_order_creation_checks_role_before_validating_lines` |
| `POST /` | rôle `ADMIN`, `Customer`, `visitor`, `anonymous` | 403 | nouveau `test_role_names_are_matched_exactly_on_every_protected_route` |
| `POST /` | chacun des 4 rôles autorisés (`customer`, `client`, `admin`, `service_account`) | 201 ; le client de la commande est `X-User-Id`, un `customer_id` placé dans le corps est ignoré | nouveau `test_every_order_creator_role_is_accepted_and_the_customer_comes_from_the_gateway_header` |
| `GET /`, `GET /{id}` | sans identité ; `catalog_manager` | 401 ; 403 | existant `test_order_list_rejects_missing_rights_and_out_of_range_pagination`, `test_get_order_of_another_customer_returns_404` |
| `GET /`, `GET /{id}`, `GET /summary` | rôle `ADMIN`, `Customer`, `visitor`, `anonymous` | 403 | nouveau (même test paramétré) |
| `GET /{id}` | **client A lit la commande du client B** | **404** (jamais 403, l'existence n'est pas révélée) ; le propriétaire 200 ; `ops` 200 | existant `test_get_order_of_another_customer_returns_404` |
| `GET /` | client : liste limitée à ses commandes ; `customer_id` visible seulement du compte de service | 200 filtré | existant `test_order_list_applies_scope_before_pagination_and_count`, `test_service_account_receives_customer_id`, `test_customers_never_receive_customer_id` |
| `GET /summary` (interne) | sans identité ; `customer`, `catalog_manager` ; lecteurs internes | 401 ; 403 ; 200 | existant `test_summary_is_a_static_route_reserved_for_internal_readers`, `test_summary_binds_configured_windows_and_returns_sales_window` |
| `GET /best-sellers` | anonyme | 200 (public, sans `security`) | existant `services/order/tests/unit/test_best_sellers.py` (dans la grande exécution) ; absence de `security` : nouveau test de déclaration |
| OpenAPI | 4 routes protégées avec `security`, 3 publiques sans | passe | nouveau `test_openapi_declares_bearer_on_every_protected_route_and_only_there` |

### inventory

| Route | Cas | Code obtenu | Test |
|---|---|---|---|
| `GET /v1/inventory`, `GET /v1/inventory/{sku}` | sans identité ; `client`, `customer`, `seller`, `catalog_manager` ; `ops`, `logistics`, `analyst`, `admin`, `service_account` | 401 ; 403 ; 200 | existant `test_anonymous_single_stock_and_grouped_stock_require_identity`, `test_stock_role_matrix` (9 rôles) |
| `PUT`, `DELETE /v1/inventory/{sku}` | `customer`, `client`, `seller`, `catalog_manager`, `analyst` ; `ops`, `logistics`, `admin`, `service_account` | 403, avant la validation du corps ; 200 (PUT) / 204 puis 404 (DELETE) | existant `test_stock_put_checks_role_before_body_validation`, `test_stock_writers_can_create_and_replay_stock_put`, `test_delete_denies_non_writers_before_touching_stock`, `test_delete_returns_204_then_404_on_replay` |
| les 4 routes protégées | sans en-têtes ; `X-User-Id` seul ; `X-User-Role` seul | 401 (12 cas, dont PUT et DELETE, absents des tests existants) | nouveau `test_every_protected_route_requires_both_identity_headers` |
| les 4 routes protégées | rôle `ADMIN`, `Ops`, `visitor`, `anonymous` | 403 (16 cas) | nouveau `test_role_names_are_matched_exactly_on_every_protected_route` |
| `POST /v1/reservations`, `.../confirm`, `.../release` (compte de service, appelées par order) | sans en-têtes ; **rôle `client`** | **201 et 204 : aucun contrôle d'identité ni de rôle dans le service** (voir « Défauts constatés ») | nouveau `test_reservation_routes_read_no_identity_so_the_gateway_404_is_their_only_barrier` |
| OpenAPI | 4 routes protégées avec `security` ; 3 routes de réservation sans `security` et décrites « Route interne » | passe | nouveau `test_openapi_declares_bearer_on_every_protected_route_and_only_there` |

### delivery

| Route | Cas | Code obtenu | Test |
|---|---|---|---|
| `GET /v1/orders/{id}/shipments`, `GET /v1/shipments/{id}` | sans identité ; **client B lit les expéditions du client A** ; propriétaire ; `ops` | 401 ; **404** ; 200 ; 200 | existant `test_other_customer_cannot_read_shipments`, `test_customer_aliases_can_only_read_their_own_shipments` |
| mêmes routes | `seller`, `catalog_manager` (même propriétaire) | 403 | existant `test_catalog_aliases_cannot_read_even_matching_shipment_owner` |
| `POST /{id}/events`, `POST /hubs/assign`, `POST /hubs/{id}/assign`, `GET /hubs/{id}` | rôle `client` ; `ops`, `logistics`, `admin` (écriture), `analyst`, `service_account` (lecture seule) | 403 sans effet en base ; 200 ; 403 pour l'écriture des lecteurs | existant `test_ops_guard_precedes_event_or_hub_write_...`, `test_internal_delivery_read_and_write_permissions` (5 rôles), `test_assign_prefers_open_hub_and_reroutes_saturated_to_neighbour` |
| `GET /hubs`, `GET /shipments/delays`, `GET /shipments/by-orders` | `customer` / `client` | 403 | existant `test_hub_list_returns_held_places_and_persisted_status`, `test_shipment_delays_...`, `test_bulk_shipment_reads_require_internal_role_and_at_most_50_order_ids` |
| les 9 routes protégées | sans en-têtes ; `X-User-Id` seul ; `X-User-Role` seul | 401, aucune transaction ouverte (27 cas) | nouveau `test_every_protected_route_requires_both_identity_headers` |
| les 9 routes protégées | rôle `OPS`, `Logistics`, `visitor`, `anonymous` | 403, aucune transaction ouverte (36 cas) | nouveau `test_role_names_are_matched_exactly_on_every_protected_route` |
| `POST /v1/shipments` (compte de service, appelée par order) | sans en-têtes ; **rôle `client`** avec `customer_id` choisi par l'appelant | **201 : aucun contrôle** ; l'expédition est créée pour le `customer_id` du corps | nouveau `test_shipment_creation_reads_no_identity_so_the_gateway_404_is_its_only_barrier` |
| OpenAPI | 9 routes protégées avec `security` ; création interne sans `security` et décrite « Route interne » | passe | nouveau `test_openapi_declares_bearer_on_every_protected_route_and_only_there` |

### dashboard_api (`/v1/dashboard`, lecture seule)

| Route | Cas | Code obtenu | Test |
|---|---|---|---|
| `overview`, `orders`, `hubs`, `shipments/delays`, `stock`, `services`, `access`, `stream` | `X-User-Role` sans `X-User-Id` ; `seller` (200 seulement pour `overview`, 403 ailleurs) ; `customer` ; `analyst` sur `access` | 401 ; 200 ou 403 ; 403 ; 403 | existant `test_dashboard_roles_and_anonymous_matrix` |
| `metrics` | sans identité ; `customer` | 401 ; 403 | existant `test_metrics_check_role_and_window` |
| les 9 routes (`metrics` comprise) | identité blanche (`" "`) avec rôle `admin` | 401 (9 cas) | nouveau `test_blank_identity_and_unknown_roles_are_refused_on_every_protected_route` |
| les 9 routes | rôle `ADMIN`, `visitor`, `anonymous` | 403 (27 cas) | nouveau (même test paramétré) |
| OpenAPI | les 9 routes avec `security`, `healthz` et `readyz` sans | passe | nouveau `test_openapi_declares_bearer_on_every_protected_route_and_only_there` |

Appels sortants du tableau de bord vers les autres services : la double de test de `test_dashboard.py` impose
`X-User-Id: dashboard-api` et `X-User-Role: service_account` à chaque requête (assertion dans `Sources.get`).

### payment

| Route | Cas | Code obtenu | Test |
|---|---|---|---|
| `POST /v1/payments` (compte de service, appelée par order) | sans en-têtes ; **rôle `client`** | **201 : aucun contrôle d'identité ni de rôle** | nouveau `test_payment_capture_reads_no_identity_so_the_gateway_404_is_its_only_barrier` |
| OpenAPI | aucun `securitySchemes`, route décrite « Route interne », toute route nouvelle fait échouer le test | passe | nouveau `test_openapi_has_no_security_scheme_and_marks_the_payment_route_as_internal` |

### Appels entre services (compte de service)

Ce qui existe côté appelant : catalog envoie `service_account` à inventory (`adapters/inventory.py`), order envoie
`service_account` au catalog (`adapters/gateways.py`, vérifié par `services/order/tests/integration/test_postgres.py`
ligne 184, test d'intégration non rejoué ici), dashboard envoie `service_account` (test ci-dessus). Côté appelé, la
liste « réservé au compte de service ou aux lecteurs internes » est vérifiée pour `/v1/catalog/prices` (403 pour un
client), `/v1/inventory` (403 pour un client), `/v1/orders/summary` (403 pour un client) et `/v1/hubs`, `/v1/shipments/delays`,
`/v1/shipments/by-orders` (403 pour un client). Elle **n'est pas** appliquée par le service pour `/v1/reservations`,
`/v1/payments` et `POST /v1/shipments` (voir ci-dessous).

## Défauts constatés

1. **Routes internes sans contrôle dans le service (défense en profondeur).** `inventory` (`/v1/reservations`,
   `/confirm`, `/release`), `payment` (`POST /v1/payments`) et `delivery` (`POST /v1/shipments`) ne lisent ni
   `X-User-Id` ni `X-User-Role`. Un appel portant le rôle `client`, ou aucun en-tête, est accepté (201 ou 204, tests
   ci-dessus). La seule barrière est le gateway (`location = /v1/reservations`, `/v1/payments`, `/v1/shipments` →
   404, vérifié par `services/auth/tests/integration/test_gateway_routing.py::test_internal_service_routes_return_404`,
   test « live » non rejoué ici) et l'absence de port publié. Conséquence : toute machine du réseau compose peut
   réserver ou libérer du stock, capturer un paiement ou créer une expédition au nom de n'importe quel
   `customer_id`. **Non corrigé** : le correctif n'est pas petit (il faut que order envoie `service_account` à
   inventory, payment et delivery, ajouter la garde dans les trois services, adapter leurs tests et les tests
   S2 de bout en bout). Les tests ci-dessus figent le comportement actuel et disent comment les remplacer.
2. **Pas de cloisonnement par vendeur dans le catalogue.** Un vendeur peut modifier, archiver, restaurer, supprimer
   le produit d'un autre vendeur, par REST comme par GraphQL, et poser ses promotions. C'est la décision documentée de
   `docs/adr/0005-modele-de-roles.pdf` (amendement du 2026-12-11), pas une régression ; le test nouveau la fige.
3. **Contrôle de l'identité en blanc.** Le tableau de bord refuse un `X-User-Id` blanc (401) ; les autres services
   n'ont pas ce test et n'ont pas été vérifiés sur ce point. Sans conséquence derrière le gateway, qui pose un
   identifiant issu du jeton.

## Ce qui n'est PAS couvert

- **La vérification du JWT** (signature, expiration, algorithme `none`, audience) : c'est le rôle de `auth`
  (`services/auth/tests/unit/test_security_matrix.py`, `test_tokens.py`), non rejoués pour cette matrice.
- **Le gateway réel** : l'écrasement de `X-User-Id` / `X-User-Role` envoyés par un client, les 404 des routes internes
  et les 401 avant chaque route protégée sont vérifiés par `test_gateway_routing.py` et par le test en direct du contrôle des rôles (scénario S6)
  (marqués « live », pile requise). Ils n'ont pas été lancés (aucun conteneur de la pile n'a été touché) : leur résultat n'est
  pas établi ici.
- **Les 2xx des écritures du catalogue sur MongoDB réel** (`tests/integration/test_rest_api.py`, testcontainers) et
  les routes d'`order` contre PostgreSQL réel (`tests/integration/test_postgres.py`) : Docker non sollicité.
- **La confiance dans les en-têtes** : un appelant qui atteint un service sans passer par le gateway peut fabriquer
  n'importe quel rôle. Aucun test (ni mTLS, ni politique réseau) ne le couvre ; le modèle suppose qu'aucun port de
  service n'est publié hors du réseau compose.
- **L'OpenAPI ne distingue pas les rôles** : `security` indique « jeton requis », pas quel rôle. Les rôles sont dans
  `roles.py` et dans les réponses 401/403 de chaque route. `GET /v1/catalog/products` accepte facultativement un jeton
  (`include_archived`) sans le déclarer, car la lecture non authentifiée est déclarée sans `security`.
- **Les limites de GraphQL** (introspection, profondeur, coût des requêtes) et la limitation de débit NGINX.
- **Les cas hors des rôles de `roles.py`** autres que les quatre libellés essayés (`ADMIN`, variantes de casse,
  `visitor`, `anonymous`) : les gardes comparent le rôle exactement, sans normalisation, comme le montre le test.
