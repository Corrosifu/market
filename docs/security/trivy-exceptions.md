# Exceptions du contrôle Trivy

Le job `quality` de la CI analyse chaque image construite avec Trivy v0.77.0 (gravité HIGH et CRITICAL, vulnérabilités avec correctif publié). Le fichier `.trivyignore` à la racine liste les risques acceptés. Cette page dit lesquels et pourquoi.

## Corrigé le 2026-12-06

- Les dix images Python partent de `python:3.12.16-slim-bookworm`, épinglée par digest (elles partaient de `python:3.12.10-slim`, Debian 12.11 : 56 vulnérabilités par image, il en reste 3 identifiants).
- La passerelle part de `nginx:1.30.8-alpine` (épinglée par digest) et exécute `apk upgrade --no-cache` : plus aucune vulnérabilité.
- MinIO part de `alpine:3.22.8` (digest), exécute `apk upgrade --no-cache` et compile avec Go 1.26.11 : le système et la bibliothèque standard Go sont propres.

L'identifiant du compte système `minio` est désormais fixé à 10001 : `apk upgrade` ajoute un compte système (`klogd`) qui décalait sinon l'identifiant automatique et rendait illisible un volume `minio-data` existant. Un volume créé avant ce changement appartient à l'ancien identifiant : il faut le recréer (`docker compose down -v`, puis `make up-demo`).

`apk upgrade` rend la construction dépendante de la date du build : c'est le prix de correctifs pris à la source plutôt qu'attendus.

## Corrigé le 2026-12-11

- Les neuf images Python et Spark (hors MinIO et passerelle) exécutent `apt-get install --only-upgrade` sur les paquets util-linux (CVE-2026-53613) et glibc (CVE-2026-136270), corrigés par Debian après la base épinglée. À retirer quand la base les contient.

## Risques acceptés (jusqu'au 2026-12-18)

| Famille | Identifiants | Pourquoi pas corrigé |
| --- | --- | --- |
| Debian 12 des images Python | 3 (libpam, libzstd, zlib) | Correctif publié par Debian, absent de l'image de base du jour. À retirer à la publication d'une base à jour. |
| Jars de PySpark 3.5.8, SDK AWS 1.12.262, kafka-clients 3.4.1 (batch, spark-streaming) | 64 | Versions imposées par Spark 3.5.8 et Hadoop 3.3.4 (dont libthrift 0.12.0, CVE-2026-48586, corrigé en 0.24.0 seulement). Monter Spark est hors du périmètre du projet à ce stade. |
| Binaires Go de MinIO et `mc` | 44 | MinIO est archivé ; ses dépendances sont figées par le tag amont (dont klauspost/compress, CVE-2026-116591, et thrift, CVE-2026-48586). |
| hive-metastore (`apache/hive:3.1.3`, Debian 11) | 192 | Image amont non maintenue : système et jars Hadoop/Hive. |

Ces images tournent en local et ne sont pas exposées en dehors du réseau Compose. Ce n'est pas un correctif : un déploiement réel les mettrait à jour ou les remplacerait.

## Règles

- Chaque ligne de `.trivyignore` porte `exp:2026-12-18` : passé cette date, le contrôle échoue et force la revue.
- Un identifiant ignoré l'est pour toutes les images : une nouvelle image touchée par le même identifiant ne sera pas signalée avant l'expiration.
- Les identifiants viennent des images construites le 2026-12-06 ; une nouvelle vulnérabilité publiée ensuite fait échouer le contrôle.
