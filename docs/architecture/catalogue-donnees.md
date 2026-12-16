# Catalogue de données

Pour chaque jeu de données du lac : d'où il vient, qui en est responsable et quand il a été mis à jour. Le [dictionnaire de données](data-dictionary.md) détaille les colonnes ; le Hive Metastore (étape `catalog` de `make pipeline`) inscrit les tables Delta pour les lire par nom.

Le **responsable** est un rôle de l'équipe (pas une personne) : il répond de la qualité du jeu et des règles qui s'y appliquent. Il est cohérent avec les rôles de l'application ([matrice des droits](../../README.md)).

| Jeu de données | Zone | Origine | Produit par | Responsable | Fréquence de mise à jour |
|---|---|---|---|---|---|
| `shipments_events`, `orders_events` | raw | Événements Kafka `shipments.events` et `orders.events` | Étape `raw` du batch | `admin` (exploitation de la plateforme) | À chaque exécution de `make pipeline` : reprise à `max(offset) + 1` |
| `demo_*` (une table par fichier) | raw | Paquet de démonstration (ZIP, UCI Online Retail II, CC BY 4.0), contrôlé par SHA-256 | Étape `raw` | `admin` | Une seule fois par empreinte du ZIP |
| `shipment_events` | staging | Événements Kafka et `demo_delivery_events` | Étape `staging` | `logistics` | À chaque exécution, fusion par `event_id` |
| `orders`, `order_items` | staging | Événements `OrderConfirmed.v1` et `demo_orders`, `demo_order_items` ; identifiant client pseudonymisé (HMAC-SHA256) | Étape `staging` | `analyst` | À chaque exécution, fusion par `order_id` et `(order_id, line_no)` |
| `_quarantine/*` | staging | Lignes rejetées par les règles de qualité (`data/quality/rules.yaml`), avec leurs coordonnées d'origine | Étape `staging` | `analyst` | À chaque exécution |
| `order_lines` | curated | `staging.orders` et `staging.order_items`, jointure avec les offres du paquet de démonstration | Étape `curated` | `analyst` | À chaque exécution, fusion par `(order_id, line_no)` |
| `hub_daily_stats` | consumption | `staging.shipment_events`, agrégé par hub, jour UTC et provenance | Étape `consumption` | `logistics` | Recalculée entièrement à chaque exécution |
| `quality_report` | consumption | Admissions et rejets de staging, par jeu et par règle | Étape `consumption` | `analyst` | Recalculée entièrement à chaque exécution |

## Date de dernière mise à jour

La date n'est pas recopiée dans ce document : elle serait périmée à la prochaine exécution. Delta la conserve pour chaque table, avec la version et l'opération. Dans une session Spark configurée pour Delta et MinIO :

```python
spark.sql("DESCRIBE HISTORY delta.`s3a://curated/order_lines`").select("version", "timestamp", "operation").show(5)
```

`consumption.quality_report` donne l'état de la qualité à la dernière exécution ; le dictionnaire de données est régénéré par le même job.

## Limites

- Le catalogue inscrit les six tables principales de staging, curated et consumption. Les tables `raw` et la quarantaine se lisent par chemin.
- Les responsables sont des rôles décidés par l'équipe, pas une attribution formelle dans le Metastore (pas de propriété `owner` sur les tables Hive).
- La fréquence est celle d'un lot lancé à la main (`make pipeline`) : aucun ordonnanceur n'est en place.
