# Exécuter le lakehouse Market

Depuis la racine du dépôt, avec Docker Compose et la configuration locale du
projet, préparez les images et lancez le pipeline :

```sh
make fetch-data
docker compose --profile core --profile data build minio batch hive-metastore
make up
make pipeline
```

`make fetch-data` vérifie le ZIP de démonstration et le place dans
`data/demo/.cache/`, monté en lecture seule dans le job batch. Il est requis
pour inclure le paquet dans le pipeline. Quand le cache manque, `raw` le
signale et traite les événements Kafka disponibles. `make up` active les
profils `core` et `stream`, dont Kafka. `make pipeline` cible MinIO dans le
profil `data` et lance un conteneur batch par étape. La configuration Compose
requiert `MINIO_ROOT_PASSWORD`, `PSEUDONYMIZATION_KEY` et `HIVE_DB_PASSWORD`.
La clé de pseudonymisation doit comporter au moins 32 caractères.
Le montage `docs/architecture/` doit être inscriptible par le conteneur batch
pour la génération du dictionnaire.

`STAGES` vaut par défaut `raw staging curated consumption catalog`. La liste
est exécutée dans l’ordre fourni. Pour alimenter les tables sans démarrer Hive,
ou pour reprendre à partir des tables raw déjà déposées :

```sh
make pipeline STAGES="raw staging curated consumption"
make pipeline STAGES="staging curated consumption"
```

Le catalogue est facultatif. Pour le publier après un chargement, lancez
`make pipeline STAGES=catalog`. PostgreSQL doit disposer du rôle et du schéma
`hive_svc`, provisionnés à l’initialisation d’un volume PostgreSQL neuf.

## Lire les résultats

MinIO expose son API S3 à `http://127.0.0.1:9000` et sa console à
`http://127.0.0.1:9001`. Utilisez un lecteur Delta configuré avec le point
d’accès et les identifiants MinIO pour consulter les tables suivantes.

| Résultat | Chemin Delta |
| --- | --- |
| Événements et fichiers bruts | `s3://raw/shipments_events`, `s3://raw/orders_events`, `s3://raw/demo_<nom>` |
| Données typées | `s3://staging/shipment_events`, `s3://staging/orders`, `s3://staging/order_items` |
| Lignes rejetées | `s3://staging/_quarantine/<table>` |
| Lignes de commande | `s3://curated/order_lines` |
| Agrégats et qualité | `s3://consumption/hub_daily_stats`, `s3://consumption/quality_report` |

Dans Spark, utilisez `s3a://` et le point d’accès `http://minio:9000` sur
le réseau Compose. Le job `consumption` génère le
[dictionnaire de données](../docs/architecture/data-dictionary.md).
Les chemins, les clés et la lecture des versions sont détaillés dans
l’[architecture du lakehouse](../docs/architecture/lakehouse.md).

## Rejouer

Relancez `make pipeline` sur le même volume MinIO. Raw reprend les offsets
Kafka enregistrés et saute un dépôt du ZIP déjà terminé pour la même
empreinte. Staging et curated fusionnent par clé. Consumption recalcule ses
tables. Gardez la même clé de pseudonymisation entre les exécutions et lancez
un seul pipeline à la fois. Si un topic Kafka est recréé sous le même nom,
traitez explicitement son historique Delta avant de réutiliser ses offsets.

## Lancer les tests en local

Construisez la cible `test` de l’image batch et lancez les tests avec Spark et
des tables Delta temporaires. Les commandes ci-dessous utilisent un shell
compatible POSIX depuis la racine du dépôt.

```sh
docker build -f infra/spark-batch/Dockerfile --target test -t market-batch-test .
docker run --rm --network none --memory 2g -e PYTHONDONTWRITEBYTECODE=1 \
  -e 'PYSPARK_SUBMIT_ARGS=--conf spark.databricks.delta.snapshotPartitions=2 --conf spark.sql.shuffle.partitions=4 pyspark-shell' \
  --mount "type=bind,source=$(pwd)/pyproject.toml,target=/app/pyproject.toml,readonly" \
  --mount "type=bind,source=$(pwd)/data/spark_jobs/batch/tests,target=/app/data/spark_jobs/batch/tests,readonly" \
  market-batch-test python -m pytest -p no:cacheprovider -m 'not live' \
  data/spark_jobs/batch/tests data/quality/tests
```

## Source et périmètre

Le volet historique du paquet Market v3.1 (v3 plus surcouche) est issu d’**UCI Online Retail II**
(Daqing Chen, 2012), sous licence **CC BY 4.0**. Le paquet complète cet extrait
avec des données synthétiques pour la marketplace. [Notice UCI](https://doi.org/10.24432/C5CG6D) · [Paquet Market v3.1](demo/README.md)

Le périmètre actuel écarte Delta Live, Z-ORDER et les optimisations Delta,
l’évolution automatique des schémas, ainsi que la planification et le pilotage
des étapes par Airflow ou équivalent. Le tableau de bord est prévu en S6 et
l’exposition Prometheus des mesures du lakehouse en S7.
