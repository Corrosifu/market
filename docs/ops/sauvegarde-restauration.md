# Sauvegarde et restauration des bases Market

## Vérifier une sauvegarde

Depuis la racine du dépôt, avec Python 3.12 et les services Compose `postgres` et
`mongo` démarrés, vérifier que `COMPOSE_PROJECT_NAME` désigne le projet voulu
avant de lancer `python scripts/ops/backup_restore_check.py`. Suspendre les écritures pendant
la vérification pour que les comptes sources correspondent au contenu des archives.

La commande exporte les bases `market` avec `pg_dump -Fc` et `mongodump --archive`.
Elle vérifie que la cible PostgreSQL créée depuis `template0` est vierge et que la
cible MongoDB est absente, puis restaure les archives dans
`market_restore_check` et `market_restore_check_mongo`. Elle compare les comptes
de `orders.orders`, `orders.order_lines`, `inventory.stock`, `delivery.shipments`
et de la collection MongoDB `products`.

Les dumps contiennent toutes les données des bases sources, y compris les
empreintes de mots de passe et les données pseudonymisées. Les archives sont
stockées en clair dans des répertoires `artifacts/backups/restore-*` ignorés
par Git et créés avec des droits `0700` sous POSIX. Sous Windows, ces droits ne s’appliquent pas : protéger `artifacts/backups` par les droits du dossier utilisateur et supprimer les archives après la démonstration.
Ces répertoires s’accumulent sans rotation automatique. Supprimer manuellement
les répertoires `restore-*` devenus inutiles après avoir vérifié quelles archives
sont encore nécessaires. Après comparaison et suppression des bases jetables,
la commande publie `artifacts/backups/restore-report.json`.
Les chemins d’archives dans le rapport sont relatifs à la racine du dépôt.
En cas d’erreur, la commande renvoie un code non nul et le rapport de la
dernière vérification réussie reste disponible. Les deux noms de bases jetables
sont réservés à cette opération. Si un nom est déjà occupé, examiner la base
existante avant toute intervention.

## Restaurer dans de nouvelles bases

Sur l’instance de récupération, sélectionner dans le rapport les archives à
restaurer. Vérifier `COMPOSE_PROJECT_NAME` avant d’exécuter les commandes.
Depuis Git Bash ou un shell POSIX, remplacer `restore-XXXX` par le répertoire
indiqué et choisir des noms de bases de destination neufs. Ne jamais cibler la
base `market` dans PostgreSQL ou MongoDB. Les
redirections transmettent les archives binaires aux outils dans les conteneurs.

```sh
set -e
pg_dump_path=artifacts/backups/restore-XXXX/postgres.dump
mongo_dump_path=artifacts/backups/restore-XXXX/mongo.archive

mongo_target_exists=$(docker compose exec -T mongo mongosh --quiet --eval \
  "db.getMongo().getDBNames().includes('market_recovered_mongo')")
test "$mongo_target_exists" = false

docker compose exec -T postgres psql -U postgres -d postgres -v ON_ERROR_STOP=1 \
  -c 'CREATE DATABASE market_recovered TEMPLATE template0'
docker compose exec -T postgres pg_restore -U postgres -d market_recovered \
  --exit-on-error --no-owner --no-privileges < "$pg_dump_path"

docker compose exec -T mongo mongorestore --archive --stopOnError \
  '--nsFrom=market.*' '--nsTo=market_recovered_mongo.*' < "$mongo_dump_path"
```

Comparer les comptes de ces bases avec le rapport. Recréer les rôles et
réappliquer les propriétaires et droits PostgreSQL avant de rediriger les
services. Vérifier également l’accès aux données avec les comptes applicatifs.

## Limites

La vérification s’effectue sur un seul poste et s’appuie sur des sauvegardes
logiques ponctuelles. Les archives locales partagent le risque de perte du
disque. Il n’y a ni sauvegarde continue, ni restauration à un instant donné, ni
instantané commun aux deux moteurs. Les comptes vérifient le nombre de lignes
ou de documents, tandis que le test de restauration vérifie aussi deux empreintes
PostgreSQL. Les rôles globaux PostgreSQL, Kafka et le stockage objet restent
hors du périmètre de cette sauvegarde.
