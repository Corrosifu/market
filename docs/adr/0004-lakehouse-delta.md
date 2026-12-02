# 0004. Lakehouse Delta sur stockage S3

- Statut : accepté
- Date : 2026-11-27

## Contexte

L'étape lakehouse doit rejouer les événements de la plateforme et le
jeu de démonstration, conserver leur provenance et rendre les résultats
consultables avec Spark et par des lecteurs Delta indépendants.

## Options étudiées

| Option | Avantage | Limite |
| --- | --- | --- |
| Kafka en batch et Delta sur MinIO | Relecture par offsets, transactions, contraintes et versions | Dépend de la rétention Kafka et du stockage objet |
| Extractions PostgreSQL des services | Accès direct aux états courants | Droits croisés, couplage aux schémas et absence de l'historique des événements |
| Parquet seul sur stockage objet | Format ouvert et simple à lire | Transactions, remplacements ciblés et contraintes à gérer dans les jobs |

## Décision

Les jobs PySpark écrivent quatre zones Delta sur MinIO. Raw lit
`shipments.events` et `orders.events` en batch, avec une borne de fin Kafka
`latest` par lecture, et charge le ZIP vérifié par `make fetch-data` en lecture
seule. Les sources restent accessibles par chemin. Le catalogue Hive Metastore,
adossé au PostgreSQL du projet, enregistre les tables Delta par nom et par
emplacement. La compatibilité du client Hive 2.3.9 de Spark avec le Metastore 3.1.3 a été vérifiée par un essai : `SHOW TABLES` et `SELECT` par nom depuis une session Spark indépendante.

### Raw et rejeu

- `s3a://raw/shipments_events` et `s3a://raw/orders_events` sont append-only.
  Les colonnes sont `topic`, `partition`, `offset`, `key` et `value` en
  chaîne, `kafka_timestamp` et `ingested_at`. Chaque partition reprend à
  `max(offset) + 1`, ou à `earliest` pour une partition encore absente.
  L'insertion est protégée par la clé `(topic, partition, offset)`. Les
  offsets sont déduits des transactions Delta validées. Kafka signale comme
  erreur un offset devenu indisponible.
- Chaque fichier du paquet devient une table `s3a://raw/demo_<nom sans extension>`.
  Le CSV conserve les en-têtes et les champs en chaînes. Le JSONL conserve
  chaque enregistrement en texte dans `content`. Les autres fichiers de
  l'archive sont conservés en texte intégral dans `content`, sans exécution.
  `_source_file` est le chemin dans le ZIP, `_line_no` le numéro
  d'enregistrement à partir de 1, hors en-tête CSV. Chaque écriture remplace
  les lignes du fichier par `replaceWhere`. Les événements
  `RETURN_PROCESSED` restent dans la table brute.
- Staging fusionne les événements par `event_id` et les commandes par
  `order_id`. Curated fusionne les lignes par `(order_id, line_no)`.
  Consumption recalcule ses agrégats.

### Mapping vers staging et curated

Les en-têtes ci-dessous ont été lus dans le ZIP épinglé de l'[ADR 0001](0001-jeu-de-donnees-de-demonstration.md).
La source réelle est UCI Online Retail II (Chen, 2012), sous licence
[CC BY 4.0](https://doi.org/10.24432/C5CG6D).

| Fichier | En-tête exact dans l'ordre |
| --- | --- |
| `tables/delivery_events.csv` | `event_id,shipment_id,event_sequence,event_type,event_at,hub_id,occupancy_delta,provenance_kind` |
| `tables/orders.csv` | `order_id,source_invoice,customer_id,shipping_address_id,ordered_at_source,ordered_at,currency,merchandise_total_gbp,simulated_status,simulated_refund_gbp,simulated_net_paid_gbp,provenance_kind,provenance_fields` |
| `tables/order_items.csv` | `order_item_id,order_id,product_id,seller_id,quantity,unit_price_gbp,line_total_gbp,source_row_id,provenance_kind,provenance_fields` |
| `tables/offers.csv` | `offer_id,product_id,seller_id,hub_id,provenance_kind` |

| Destination | Plateforme | Démonstration |
| --- | --- | --- |
| `staging.shipment_events.event_id`, `occurred_at` | Enveloppe `ShipmentStatusChanged.v1` | `delivery_events.event_id`, `event_at` (UTC) |
| `staging.shipment_events.shipment_id`, `status`, `hub_id`, `occupancy_delta` | Champs homonymes de `payload` | `delivery_events.shipment_id`, `event_type`, `hub_id`, `occupancy_delta` (entier nullable) |
| `staging.orders.order_id`, `customer_pseudo_id` | `payload.order_id`, HMAC de `payload.customer_id` | `orders.order_id`, HMAC de `orders.customer_id` |
| `staging.orders.total_gbp`, `created_at` | `payload.total_gbp` converti en décimal, `occurred_at` de l'enveloppe `OrderConfirmed.v1` | `orders.merchandise_total_gbp` converti en décimal, `ordered_at` (UTC) |
| `source`, `provenance_kind` dans staging | Constantes `platform` et `platform` | Constante `demo` et `provenance_kind` du fichier source |
| `curated.order_lines.order_id`, `line_no` | `payload.order_id` et position dans `payload.lines`, à partir de 1 | `order_items.order_id` et position dans la commande, ordonnée par `_line_no` du fichier avant filtrage |
| `curated.order_lines.sku`, `quantity`, `unit_price_gbp`, `provenance_kind` | `lines[].sku`, `lines[].quantity`, `NULL`, `platform` | `offers.offer_id` joint sur `(product_id, seller_id)`, `order_items.quantity`, `order_items.unit_price_gbp` (décimal), `order_items.provenance_kind` |

### Qualité et accès

Raw contient des données personnelles. Limite assumée pour la démonstration : le job batch s'authentifie avec le compte racine de MinIO (pas de compte de service par compartiment) et l'accès réseau se limite à `127.0.0.1` et au réseau du compose ; des comptes à moindre privilège restent à faire. Staging
recalcule l'identifiant client par HMAC-SHA256 sur le `sub` de la plateforme ou
sur l'identifiant déjà pseudonymisé du paquet. Le résultat est un hexadécimal
minuscule sur 64 caractères. La clé `PSEUDONYMIZATION_KEY` reste hors dépôt,
hors tables et hors journaux. Les courriels, noms et adresses sont retirés.

Une ligne qui échoue à une règle va dans `s3a://staging/_quarantine/<table>`
avec un `payload` JSON débarrassé des données personnelles en clair, `rule`
et `quarantined_at`. Les clés de rejeu sont `(topic, partition, offset)` et
`(_source_file, _line_no)`. Curated impose la contrainte Delta
`quantity_positive` sur `quantity > 0`.

`consumption.hub_daily_stats` regroupe les événements par hub, jour UTC et
provenance. Elle compte les entrées (`occupancy_delta = 1`), les sorties
(`-1`) et les expéditions distinctes. `consumption.quality_report` expose
les lignes contrôlées et rejetées par jeu de données et par règle.

## Conséquences

- MinIO archivé en amont : plan B SeaweedFS ou Garage. Le tag MinIO épinglé est
  construit depuis ses sources. Un remplacement doit repasser la vérification
  Delta via S3A et la relecture par un client Delta indépendant.
- Le premier chargement Kafka dépend de la rétention du broker. La
  recréation d'un topic avec le même nom exige de traiter explicitement son
  historique Delta avant de reprendre les offsets.
- Le remplacement des fichiers de démonstration est transactionnel par
  table. Une version précédente d'une table Delta reste lisible selon la
  rétention du journal et de ses fichiers.

## Alternative écartée à citer à l'oral

Les extractions PostgreSQL auraient exigé des accès interservices et n'auraient
pas conservé les événements tels qu'ils ont été publiés.
