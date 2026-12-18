# Lakehouse Delta de Market

Les jobs PySpark traitent en lot les événements Kafka et le paquet de
démonstration. Ils écrivent des tables Delta via S3A dans quatre compartiments
MinIO. La configuration Compose conserve les données dans le volume `minio-data`.

```text
Kafka (shipments.events, orders.events) ──┐
ZIP de démonstration vérifié ─────────────┴─> raw ──> staging ──> curated
                                                │                  ↑
                                                └── demo_offers ───┘

staging ────────────────────────> consumption (agrégats et qualité)
      └─> staging/_quarantine ──↗

staging, curated, consumption ──┬─> dictionnaire Markdown
                                └─> Hive Metastore (catalog, facultatif)
```

## Tables et rejeu

| Zone | Tables sous `s3a://<zone>/` | Clé de fusion ou de regroupement |
| --- | --- | --- |
| `raw` | `shipments_events`, `orders_events` | `(topic, partition, offset)` |
| `raw` | `demo_<nom sans extension>`, une table par fichier du ZIP | Remplacement par `_source_file`, enregistrements repérés par `_line_no` |
| `staging` | `shipment_events` | `event_id` |
| `staging` | `orders` | `order_id` |
| `staging` | `order_items` | `(order_id, line_no)` |
| `staging` | `_quarantine/shipment_events`, `_quarantine/orders`, `_quarantine/order_items` | `(topic, partition, offset)` pour Kafka, `(_source_file, _line_no)` pour le ZIP |
| `curated` | `order_lines` | `(order_id, line_no)` |
| `consumption` | `hub_daily_stats`, `quality_report` | `(hub_id, day, provenance_kind)` et `(dataset, rule)` respectivement |

- **Raw.** Les tables Kafka sont en ajout seul. La lecture batch repart de
  `max(offset) + 1` pour chaque partition inscrite dans Delta et de `earliest`
  pour les nouvelles partitions. Elle s’arrête à `latest` et échoue si un
  offset demandé est devenu indisponible. Un `MERGE` insère seulement les
  offsets absents. Le ZIP est contrôlé par SHA-256. Raw conserve les champs
  CSV sous forme de chaînes, le JSONL par ligne et les autres fichiers en
  texte. Les événements `RETURN_PROCESSED` du paquet restent dans la zone brute, et la règle de statut de staging les admet pour la source de démonstration.
  `replaceWhere` remplace les enregistrements du fichier traité. Le marqueur
  Delta `s3a://raw/_demo_ingested` enregistre l’empreinte après le dépôt complet.
  Une relance saute le dépôt pour cette empreinte et reprend un dépôt interrompu
  sans marqueur en retraitant les fichiers.
- **Staging.** Les événements `ShipmentStatusChanged.v1` et `OrderConfirmed.v1`
  sont projetés et typés, puis réunis avec `demo_delivery_events`, `demo_orders`
  et `demo_order_items`. Staging déduplique les lignes admises et les écrit par
  `MERGE`, avec priorité à la plateforme en cas de collision. `line_no` part de
  1 et vient de la position dans `lines` côté Kafka ou de l’ordre du fichier
  dans la commande côté démo. `provenance_kind` distingue la provenance des
  données et `source` identifie leur origine technique (`platform` ou `demo`).
- **Curated.** Le SKU démo provient de `raw.demo_offers.offer_id`, joint sur
  `(product_id, seller_id)`. Le prix unitaire des lignes plateforme est nul.
  La table `order_lines` reçoit la contrainte Delta
  `quantity_positive CHECK (quantity > 0)` avant le premier `MERGE`.
- **Consumption.** Les tables sont recalculées et écrasées à chaque exécution.
  `hub_daily_stats` agrège les expéditions par hub, jour UTC et provenance.
  `entered` et `exited` comptent les événements avec `occupancy_delta` égal
  respectivement à `1` et `-1`. `shipments` compte les expéditions distinctes.
  `quality_report` agrège les admissions et les rejets de staging.

## Pseudonymisation et qualité

Raw contient des données personnelles. Dans staging, l’identifiant client est
pseudonymisé par HMAC-SHA256 à partir du `customer_id` (le `sub` du jeton) transmis dans l’événement de
commande ou de l’identifiant déjà pseudonymisé du paquet. Le driver calcule le
HMAC pour chaque identifiant distinct et joint le résultat sous la forme
`customer_pseudo_id`, hexadécimal minuscule de 64 caractères.
`PSEUDONYMIZATION_KEY` est fournie à l’exécution et reste hors dépôt, hors tables
et hors journaux. La projection retire les identifiants clients en clair, les
courriels, les noms et les adresses des sorties de staging et de la quarantaine.

Les expressions SQL de `data/quality/rules.yaml` contrôlent notamment les
identifiants, les dates, les statuts, la variation
d’occupation, les montants et les quantités. Staging conserve les rejets dans
`_quarantine/<table>` avec les coordonnées de la source, un `payload` JSON
projeté, `rule` et `quarantined_at`. Pour un événement mal formé, le motif
`malformed_event` a priorité. Pour les autres rejets, `rule` contient le
premier échec dans l’ordre du YAML. [Règles de qualité](../../data/quality/rules.yaml)

Dans `quality_report`, `checked` est le total des lignes admises dédupliquées
et des rejets conservés pour le jeu de données. Ce total est commun à ses
règles et motifs techniques. `failed` compte les lignes par premier motif
de rejet. Les violations secondaires échappent donc au rapport. `run_at`
date le calcul.

## Lecture et catalogue

Spark lit une version antérieure conservée par Delta en passant `versionAsOf`
au lecteur. L’historique et les fichiers correspondants doivent être présents.
Par exemple, dans une session Spark configurée pour Delta et MinIO :

```python
spark.read.format("delta").option("versionAsOf", 0).load("s3a://curated/order_lines")
```

`consumption` génère le [dictionnaire de données](data-dictionary.md) à partir
des schémas Delta présents dans staging, curated et consumption, quarantaine
comprise. Compose monte `docs/architecture/` sur `/out`. Si l’écriture du
Markdown échoue, le job signale l’erreur et conserve les résultats Delta.

Pour chaque jeu, l'origine, le responsable et la fréquence de mise à jour sont dans le [catalogue de données](catalogue-donnees.md).

`make pipeline` démarre Hive Metastore seulement si `STAGES` inclut `catalog`.
Hive 3.1.3 stocke ses métadonnées dans le schéma `hive_svc` du PostgreSQL du
projet. L’étape inscrit les six tables principales présentes dans staging,
curated et consumption comme tables externes Delta. Un client Spark configuré
pour Delta et le Metastore peut les lire par nom. Avec les étapes par défaut, un échec du catalogue est signalé par
un avertissement et `make pipeline` sort avec le code 0 ; si `catalog` est
demandée explicitement (`STAGES=catalog`), l'échec rend un code non nul. Les lectures par chemin restent disponibles.

## Limites du déploiement local

- MinIO est compilé depuis un tag épinglé. Le dépôt amont est archivé. SeaweedFS
  ou Garage sont les solutions de repli envisagées. [Dépôt MinIO](https://github.com/minio/minio)
- Les jobs s’authentifient avec le compte racine MinIO. L’API et la console
  sont publiées sur `127.0.0.1`. Les accès S3 utilisent HTTP sans TLS sur le
  réseau local. Ce déploiement fonctionne sans haute disponibilité.
- Hive 3.1.3 appartient à une branche en fin de maintenance. Le catalogue peut
  être omis. [Versions Apache Hive](https://hive.apache.org/general/downloads/)

[Décision d’architecture 0004](../adr/0004-lakehouse-delta.pdf) · [Guide d’exécution](../../data/README.md)
