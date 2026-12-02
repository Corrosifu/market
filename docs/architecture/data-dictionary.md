# Dictionnaire de données Market

Ce document est généré à partir des schémas Delta présents au moment de l'exécution.
La zone `raw` conserve les événements Kafka et les fichiers de démonstration bruts
sous accès restreint. Le dictionnaire détaille les tables de `staging`, `curated`
et `consumption`, y compris la quarantaine de staging.

La source réelle du paquet de démonstration est UCI Online Retail II (Chen, 2012),
sous licence CC BY 4.0. [Notice du jeu de données](https://doi.org/10.24432/C5CG6D)

L'identifiant client de `staging.orders` est pseudonymisé par HMAC-SHA256.

## `staging.shipment_events`

| Colonne | Type Spark | Description |
| --- | --- | --- |
| `event_id` | `string` | Identifiant de l'événement. |
| `shipment_id` | `string` | Identifiant de l'expédition. |
| `status` | `string` | Statut ou type de l'événement de livraison. |
| `occurred_at` | `timestamp` | Instant de l'événement. |
| `hub_id` | `string` | Identifiant du hub. |
| `occupancy_delta` | `int` | Variation d'occupation lors de l'événement. |
| `provenance_kind` | `string` | Provenance portée par la source. |
| `source` | `string` | Origine technique (plateforme ou paquet de démonstration). |

## `staging.orders`

| Colonne | Type Spark | Description |
| --- | --- | --- |
| `order_id` | `string` | Identifiant de la commande. |
| `customer_pseudo_id` | `string` | Identifiant client pseudonymisé en hexadécimal par HMAC-SHA256. |
| `total_gbp` | `decimal(18,2)` | Montant total de la commande en livres sterling. |
| `created_at` | `timestamp` | Instant de création de la commande. |
| `provenance_kind` | `string` | Provenance portée par la source. |
| `source` | `string` | Origine technique (plateforme ou paquet de démonstration). |

## `staging.order_items`

| Colonne | Type Spark | Description |
| --- | --- | --- |
| `order_id` | `string` | Identifiant de la commande. |
| `line_no` | `int` | Position de la ligne dans la commande, à partir de 1. |
| `sku` | `string` | SKU de la plateforme. Dans curated, identifiant de l'offre obtenu pour les lignes démo. |
| `product_id` | `string` | Identifiant du produit dans le paquet de démonstration. |
| `seller_id` | `string` | Identifiant du vendeur dans le paquet de démonstration. |
| `quantity` | `int` | Quantité de la ligne. Curated applique le CHECK `quantity_positive`. |
| `unit_price_gbp` | `decimal(18,2)` | Prix unitaire en livres sterling, absent pour les événements plateforme. |
| `provenance_kind` | `string` | Provenance portée par la source. |
| `source` | `string` | Origine technique (plateforme ou paquet de démonstration). |

## `staging._quarantine.shipment_events`

| Colonne | Type Spark | Description |
| --- | --- | --- |
| `topic` | `string` | Topic Kafka d'origine. |
| `partition` | `int` | Partition Kafka d'origine. |
| `offset` | `bigint` | Offset Kafka d'origine. |
| `_source_file` | `string` | Chemin du fichier d'origine dans le paquet de démonstration. |
| `_line_no` | `bigint` | Numéro d'enregistrement dans le fichier d'origine. |
| `payload` | `string` | Champs projetés de la ligne rejetée, sérialisés en JSON après pseudonymisation. |
| `rule` | `string` | Règle de qualité ou motif technique du rejet. |
| `quarantined_at` | `timestamp` | Instant de mise en quarantaine. |

## `staging._quarantine.orders`

| Colonne | Type Spark | Description |
| --- | --- | --- |
| `topic` | `string` | Topic Kafka d'origine. |
| `partition` | `int` | Partition Kafka d'origine. |
| `offset` | `bigint` | Offset Kafka d'origine. |
| `_source_file` | `string` | Chemin du fichier d'origine dans le paquet de démonstration. |
| `_line_no` | `bigint` | Numéro d'enregistrement dans le fichier d'origine. |
| `payload` | `string` | Champs projetés de la ligne rejetée, sérialisés en JSON après pseudonymisation. |
| `rule` | `string` | Règle de qualité ou motif technique du rejet. |
| `quarantined_at` | `timestamp` | Instant de mise en quarantaine. |

## `staging._quarantine.order_items`

| Colonne | Type Spark | Description |
| --- | --- | --- |
| `topic` | `string` | Topic Kafka d'origine. |
| `partition` | `int` | Partition Kafka d'origine. |
| `offset` | `bigint` | Offset Kafka d'origine. |
| `_source_file` | `string` | Chemin du fichier d'origine dans le paquet de démonstration. |
| `_line_no` | `bigint` | Numéro d'enregistrement dans le fichier d'origine. |
| `payload` | `string` | Champs projetés de la ligne rejetée, sérialisés en JSON après pseudonymisation. |
| `rule` | `string` | Règle de qualité ou motif technique du rejet. |
| `quarantined_at` | `timestamp` | Instant de mise en quarantaine. |

## `curated.order_lines`

| Colonne | Type Spark | Description |
| --- | --- | --- |
| `order_id` | `string` | Identifiant de la commande. |
| `line_no` | `int` | Position de la ligne dans la commande, à partir de 1. |
| `sku` | `string` | SKU de la plateforme. Dans curated, identifiant de l'offre obtenu pour les lignes démo. |
| `quantity` | `int` | Quantité de la ligne. Curated applique le CHECK `quantity_positive`. |
| `unit_price_gbp` | `decimal(18,2)` | Prix unitaire en livres sterling, absent pour les événements plateforme. |
| `provenance_kind` | `string` | Provenance portée par la source. |

## `consumption.hub_daily_stats`

| Colonne | Type Spark | Description |
| --- | --- | --- |
| `hub_id` | `string` | Identifiant du hub. |
| `day` | `date` | Date UTC de l'événement. |
| `entered` | `bigint` | Nombre d'événements d'entrée avec une variation de +1. |
| `exited` | `bigint` | Nombre d'événements de sortie avec une variation de -1. |
| `shipments` | `bigint` | Nombre d'expéditions distinctes. |
| `provenance_kind` | `string` | Provenance portée par la source. |

## `consumption.quality_report`

| Colonne | Type Spark | Description |
| --- | --- | --- |
| `dataset` | `string` | Nom de la table staging contrôlée. |
| `rule` | `string` | Règle de qualité ou motif technique du rejet. |
| `checked` | `bigint` | Lignes admises plus lignes rejetées du jeu (même dénominateur pour toutes ses règles). |
| `failed` | `bigint` | Nombre de lignes portant ce premier motif de rejet. |
| `run_at` | `timestamp` | Instant de calcul du rapport. |
