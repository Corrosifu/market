# Preuve : rôles SQL (accès réels) et charge de l'affectation de hub

Exécutée le 2026-12-16 par `infra/postgres/tests/run_roles_et_charge.sh` sur un PostgreSQL 16.8 jetable (`postgres:16.8-alpine`, même image que `docker-compose.yml`, conteneur `ec1-pg-roles` limité à 400 Mo, réseau dédié `ec1-pg-net`, détruits à la fin). Sorties brutes : [postgres-roles-et-charge-sortie.txt](postgres-roles-et-charge-sortie.txt) et [postgres-roles-et-charge-controle-negatif.txt](postgres-roles-et-charge-controle-negatif.txt).

## Ce qui a été rejoué

- Les scripts `infra/postgres/init/` ont été exécutés par le mécanisme du conteneur officiel (`/docker-entrypoint-initdb.d`, dossier monté en lecture seule, comme dans la pile), avec des mots de passe de test générés au lancement (ni affichés ni écrits). `HIVE_DB_PASSWORD` et `DASHBOARD_DB_PASSWORD` ont été fournis : les huit rôles existent (`auth`, `orders`, `inventory`, `payment`, `delivery`, `realtime`, `hive_svc`, `dashboard_svc`).
- Les migrations alembic des cinq services (`auth`, `order`, `inventory`, `payment`, `delivery`) sont passées en `upgrade head`, chacune connectée avec le rôle de son service (donc sans privilège d'administrateur, `GRANT` de `delivery_0003` compris). Tables obtenues : auth 2, delivery 36 (partitions comprises), inventory 4, orders 31, payment 2, realtime 6.
- `check-isolation.sql` (lecture du catalogue) : OK sur cette base.

## 1. Accès réels : `infra/postgres/tests/check_access.py`

Chaque rôle se connecte avec son propre mot de passe et tente SELECT, INSERT, UPDATE, DELETE et CREATE TABLE dans chaque schéma. Chaque tentative est annulée (ROLLBACK). Une opération est « REFUSE » seulement sur SQLSTATE 42501 (permission denied). Matrice (extrait de la sortie brute ; 8 rôles x 8 schémas x 5 opérations = 320 tentatives) :

| Rôle \ schéma | auth | orders | inventory | payment | delivery | realtime | hive_svc | public |
|---|---|---|---|---|---|---|---|---|
| auth_svc | tout ok | tout refusé | tout refusé | tout refusé | tout refusé | tout refusé | tout refusé | tout refusé |
| orders_svc | tout refusé | tout ok | tout refusé | tout refusé | tout refusé | tout refusé | tout refusé | tout refusé |
| inventory_svc | tout refusé | tout refusé | tout ok | tout refusé | tout refusé | tout refusé | tout refusé | tout refusé |
| payment_svc | tout refusé | tout refusé | tout refusé | tout ok | tout refusé | tout refusé | tout refusé | tout refusé |
| delivery_svc | tout refusé | tout refusé | tout refusé | tout refusé | tout ok | tout refusé | tout refusé | tout refusé |
| realtime_svc | tout refusé | tout refusé | tout refusé | tout refusé | tout refusé (1) | tout ok | tout refusé | tout refusé |
| hive_svc | tout refusé | tout refusé | tout refusé | tout refusé | tout refusé | tout refusé | tout ok | tout refusé |
| dashboard_svc | tout refusé | tout refusé | tout refusé | tout refusé | tout refusé | tout refusé (2) | tout refusé | tout refusé |

« tout ok » = les cinq opérations ont passé le contrôle de droits dans le propre schéma (un INSERT qui échoue ensuite sur une contrainte NOT NULL compte comme droit accordé). « tout refusé » = cinq refus 42501. La sortie brute donne la ligne complète par couple (rôle, schéma), cinq colonnes d'opération comprises.

Contrôle du niveau du refus : pour tous les couples sans exception, le message est « permission denied for schema ... » (le rôle n'a même pas USAGE sur le schéma voisin). Les deux couples marqués (1) et (2) ont USAGE sur le schéma (exceptions documentées) et le refus vient alors de la table (« for table ») ; CREATE y reste refusé au niveau du schéma.

### Les deux exceptions de lecture entre schémas

1. `realtime_svc` sur `delivery.hub_occupancy` (migration `delivery_0003`) : `SELECT hub_id, capacity` accordé ; `SELECT occupied`, `status`, `updated_at`, `SELECT *`, et `SELECT hub_id ... WHERE occupied > 0` (filtre sur une colonne non accordée) refusés ; UPDATE, INSERT, DELETE, CREATE TABLE refusés ; sur les 35 autres tables et partitions de `delivery` : SELECT refusé 35/35, INSERT 35/35, UPDATE 35/35.
2. `dashboard_svc` (`04-dashboard.sh`) : `SELECT *` accordé sur `realtime.stream_progress` et `realtime.hub_occupancy_window` ; refusé sur `alert_outbox`, `hub_alert_state`, `hub_presence`, `ingested_events` ; INSERT, DELETE, TRUNCATE refusés sur les deux tables lisibles ; CREATE TABLE refusé ; lecture de `delivery.hub_occupancy` refusée.

### Autres vérifications de la même exécution

- Un rôle de service (`orders_svc`) ne peut ni `SET ROLE inventory_svc`, ni `SET ROLE postgres`, ni `CREATE SCHEMA`, `CREATE ROLE`, `CREATE DATABASE` : cinq refus.
- Contrainte de stock : voir l'écart de nom ci-dessous. Dans `inventory.stock`, `INSERT available = -1` est refusé (`stock_available_nonnegative`), `INSERT reserved = -1` aussi (`stock_reserved_nonnegative`), un stock à 0 est accepté, `UPDATE available = available - 3` sur un stock de 2 est refusé, `- 2` est accepté (tombe à 0).

### Constats

- Écart de nom : le projet parle de `CHECK (stock >= 0)`. Dans la migration `0001_stock`, la table `inventory.stock` porte `available >= 0` et `reserved >= 0` (contraintes nommées `stock_available_nonnegative` et `stock_reserved_nonnegative`). Il n'y a pas de colonne `stock`. À reformuler dans la documentation, le comportement est bien celui attendu.
- Les rôles de service peuvent se connecter aux bases `postgres` et `template1` (privilège `CONNECT` accordé à PUBLIC par défaut : `01-schemas.sh` ne le retire que sur `market`). Ils n'y créent aucune table (`CREATE TABLE public...` refusé, PostgreSQL 16). Information relevée, non évaluée comme écart ; durcissement possible, non appliqué (hors périmètre).
- Lu dans `01-schemas.sh`, non testé : les rôles n'ont pas de `CONNECTION LIMIT` ni de `statement_timeout` propres.

### Contrôle négatif (les tests détectent-ils une faille ?)

Avec `EC1_NEGATIVE=1`, après les migrations, l'administrateur ajoute cinq défauts : `GRANT USAGE ON SCHEMA orders TO payment_svc`, `GRANT SELECT ON delivery.hubs TO realtime_svc`, `GRANT SELECT (occupied) ON delivery.hub_occupancy TO realtime_svc`, `GRANT SELECT ON realtime.ingested_events TO dashboard_svc`, et suppression de `stock_available_nonnegative`. Résultat : `check-isolation.sql` échoue (« Accès croisé interdit : payment_svc vers orders », il s'arrête à la première anomalie) ; `check_access.py` signale 13 écarts qui couvrent les cinq défauts (USAGE sur orders, trois lectures en trop, deux insertions de stock négatif acceptées). Les deux scripts détectent donc ces défauts, ce qui donne du poids au « 0 écart » de l'exécution normale.

## 2. Charge de l'affectation atomique : `infra/postgres/tests/charge_auto_assign.py`

Hub `HUB-CHARGE` (LOCAL, assignable, capacité 300), schéma `delivery` issu des migrations. 50 clients concurrents, chacun avec sa propre connexion (pool SQLAlchemy de 50, ouvert avant la mesure), départ synchronisé. Chaque requête est une transaction de `PostgresDelivery.transaction()` du code réel : `take_place(hub)` (UPDATE ... `occupied < capacity` ... RETURNING) et `automatic_hub()` (la constante `AUTO_ASSIGN`, importée du module, donc non copiée). Total demandé : 285 puis 400 places, 3 répétitions chacun, plus une série d'échauffement non comptée. Les 12 séries sont conformes.

Contrôles faits à chaque série : occupation jamais supérieure à 300 (sondage concurrent toutes les 2 ms au moins, contrainte `CHECK (occupied <= capacity)` de la table, et valeur finale) ; succès + refus = demandes ; occupation finale = nombre de succès (aucune place perdue ni créée) ; 285 demandes : 285 succès ; 400 demandes : exactement 300 succès et 100 refus ; pour `take_place`, les compteurs renvoyés sont exactement 1..N, sans doublon ni trou.

Résultats de l'exécution conservée (`postgres-roles-et-charge-sortie.txt`) :

| Méthode | Demandes | Succès / refus | Occupation finale | Max vu | Médiane par requête (3 séries réunies) | p95 par requête | Débit médian des 3 séries |
|---|---|---|---|---|---|---|---|
| take_place | 285 | 285 / 0 (x3) | 285 | 285 | 98,8 ms | 688,6 ms | 201 req/s |
| take_place | 400 | 300 / 100 (x3) | 300 | 300 | 128,7 ms | 1149,3 ms | 113 req/s |
| automatic_hub | 285 | 285 / 0 (x3) | 285 | 285 | 218,2 ms | 1265,5 ms | 98 req/s |
| automatic_hub | 400 | 300 / 100 (x3) | 300 | 300 | 172,7 ms | 1501,4 ms | 101 req/s |

Débit = requêtes terminées (succès et refus) divisées par la durée de la série (de 1,4 s à 4,4 s selon les séries). Les séries individuelles figurent dans la sortie brute.

### Comment lire ces chiffres (ne pas les citer comme performance de la démonstration)

- Machine : poste de développement Windows 11, 16 processeurs logiques, environ 16 Go de mémoire ; Docker Desktop 29.9.1 (machine virtuelle Linux, 16 CPU, environ 7,6 Go visibles). Un seul conteneur PostgreSQL, limité à 400 Mo de mémoire, sans limite de CPU, réglages PostgreSQL par défaut de l'image, disque de la machine virtuelle Docker.
- La pile de démonstration (une vingtaine de conteneurs) tournait en même temps et d'autres traitements utilisaient Docker : mesure bruitée. Les trois exécutions complètes faites pendant la mise au point donnent des débits médians de 98 à 236 req/s (les deux premières, non conservées, vues seulement dans la console : 236, 231, 175, 208 puis 167, 163, 192, 191 req/s ; la troisième est celle ci-dessus). Les écarts d'une exécution à l'autre atteignent donc un facteur deux ; aucune conclusion fine entre `take_place` et `automatic_hub` n'est permise.
- Cas défavorable volontaire : 50 clients visent la même ligne, les mises à jour s'exécutent donc l'une après l'autre ; la latence mesurée est surtout de l'attente de verrou (ordre de grandeur : 50 clients divisé par le débit, soit 0,2 à 0,5 s en moyenne). Elle inclut aussi le temps du client Python (une boucle asyncio, SQLAlchemy, asyncpg) sur la même machine, non séparé du temps serveur.
- Le sondage du maximum n'est pas exhaustif (échantillon toutes les 2 ms au moins) ; la garantie « jamais plus de 300 » vient de la contrainte CHECK en base, du compte final et des compteurs 1..N.

## Ce qui n'est PAS couvert

- La pile de démonstration réelle (ses rôles, ses mots de passe, son volume) n'a pas été touchée ni testée : la preuve porte sur une base neuve construite avec les mêmes scripts, migrations et image. Un écart entre cette base et la base en service (modification manuelle, ancien volume) ne serait pas vu.
- Hive : le schéma `hive_svc` est vide (le métastore crée ses tables au démarrage) ; seul l'isolement du rôle est testé, pas les droits sur les tables du métastore.
- Droits sur les séquences et les fonctions : couverts uniquement par `check-isolation.sql` (catalogue), pas par tentative réelle. Les verrous consultatifs (`pg_advisory_xact_lock`, utilisés par `delivery`) partagent un espace de clés pour tout le serveur ; non testé.
- Pas de test d'épuisement de ressources (connexions, `statement_timeout`), de `pg_hba.conf`, de chiffrement de la connexion, de sauvegarde, ni de l'exposition réseau du port 5432 sur la pile réelle. Ici le port est publié sur 127.0.0.1 seulement (port choisi par Docker) parce que les scripts Python tournent sur l'hôte ; le conteneur n'a jamais été sur `market_default`.
- Charge : un seul hub (pas de choix entre plusieurs hubs, pas de voisins : `PREFERRED_ASSIGN` n'est pas exercée), pas de hub SATURATED ni de libération en parallèle, pas de Kafka, pas de HTTP : seulement la requête SQL via le code d'accès aux données. `take_place` ne vérifie pas le type du hub ; seul `automatic_hub` filtre `LOCAL` et assignable.
- Les tentatives d'écriture sont annulées : elles prouvent le contrôle de droits (42501 ou non), pas qu'une écriture réelle réussirait en dehors des contraintes de chaque table. Les écritures de la charge, elles, sont réelles.
- L'exécution à froid sur une base neuve ne dit rien d'un stockage plein ni d'un volume de données réaliste.

## Rejouer

```
EC1_DOCKER_LOCK=<dossier de verrou> bash infra/postgres/tests/run_roles_et_charge.sh      # exécution normale
EC1_NEGATIVE=1 bash infra/postgres/tests/run_roles_et_charge.sh                           # contrôle négatif
```

Prérequis : Docker, `uv` et l'environnement du dépôt (`uv run --frozen`, aucune dépendance ajoutée). Le script crée puis supprime ses objets Docker (`ec1-*`), même en cas d'échec ; `EC1_DOCKER_LOCK` est facultatif.
