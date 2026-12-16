# 0020. PostgreSQL pour les données transactionnelles

- Statut : accepté
- Date : 2026-12-15

## Contexte

Le sujet demande une base relationnelle. Les commandes, le stock, les paiements, les comptes, les expéditions et les mesures temps réel sont des données structurées qui doivent rester cohérentes quand plusieurs requêtes se croisent : un stock ne descend jamais sous zéro, une commande n'est créée qu'une fois, un colis n'occupe qu'une place.

Cette décision rend explicite un choix déjà appliqué dans le code et la configuration. Les décisions voisines sont l'[ADR 0010](0010-saga-et-idempotence.md) (saga et idempotence), l'[ADR 0002](0002-occupation-des-hubs.md) (places des hubs, affectation atomique en SQL) et l'[ADR 0021](0021-mongodb.md) (la base du catalogue).

## Options étudiées

| Option | Avantages | Inconvénients |
|---|---|---|
| A. PostgreSQL, une instance, un schéma et un rôle par service | Contraintes `CHECK`, clés d'unicité et transactions dans la base ; isolation des droits par schéma ; une seule instance à exploiter sur ce poste | Une panne de l'instance touche tous les services ; l'isolation est logique, pas physique |
| B. Une instance PostgreSQL par service | Isolation physique, pannes indépendantes | Six instances à exploiter sur un seul poste, sans bénéfice démontrable ici |
| C. MongoDB pour toutes les données | Une seule technologie | Pas de contrainte `CHECK` ni de transaction entre tables pour le stock et la saga ; l'unicité des clés d'idempotence et l'affectation atomique d'un hub sont plus simples et plus sûres en SQL |

## Décision

Option A. Une instance PostgreSQL, six schémas et six rôles : `auth`, `orders`, `inventory`, `payment`, `delivery` et `realtime` (voir `infra/postgres/init/01-schemas.sh`). Chaque service se connecte avec son rôle et son `search_path` ; le schéma `public` est fermé à tous. Les migrations sont versionnées avec Alembic ; l'accès est asynchrone (SQLAlchemy 2, asyncpg).

Les règles métier qui ne doivent jamais être violées sont des contraintes de la base : `stock_available_nonnegative` et `stock_reserved_nonnegative` pour le stock, clés d'unicité pour l'idempotence, table d'outbox pour les événements des commandes, affectation d'un hub par une requête SQL atomique. Les plans de requête de la livraison, mesurés avec et sans index, sont dans `docs/database/explain-delivery.md`.

Un service possède son schéma et aucun autre service n'y accède : les échanges passent par les API et par Kafka.

**Écart assumé sur les clés étrangères.** Entre services, aucune clé étrangère : `product_id` et `order_id` sont des liens que le code vérifie, comme le demande l'énoncé. À l'intérieur d'un service, les clés étrangères existent (`delivery` : hubs, expéditions, articles, événements, promesses ; `inventory` : mouvements et réservations vers le stock ; `orders` : étapes de saga vers les commandes). Une exception : `orders.order_lines` n'a pas de clé étrangère vers `orders.orders`. Cette table est partitionnée par date, sa clé primaire est le couple `(id, ordered_at)`, et une clé étrangère exigerait de répéter `ordered_at` dans chaque ligne. Le choix retenu est de ne pas le faire : une commande et ses lignes sont écrites dans une seule transaction, et un contrôle de la base du 16 décembre 2026 ne montre ni ligne orpheline ni commande sans ligne. Le risque est qu'une écriture hors du service des commandes crée une ligne orpheline sans que la base la refuse. Si cela devenait un besoin, la solution serait d'ajouter `ordered_at` à `order_lines` et une clé étrangère composite.

## Conséquences

- Le jury voit des contraintes qui protègent les données quel que soit le code appelant.
- Instance unique, assumée : pas de réplique ni de bascule sur ce poste. La cible de production (réplique avec bascule) est décrite dans l'[ADR 0018](0018-haute-disponibilite.md), non réalisée.
- Il n'y a pas de transaction entre PostgreSQL et MongoDB : la cohérence entre les deux passe par la saga et ses compensations (ADR 0010).
- Les droits sont séparés par schéma, mais une même instance reste un point commun de défaillance.

## Alternative écartée à citer à l'oral

« Pourquoi pas une base par service ? » C'est le schéma de production habituel, mais sur un poste unique cela ajoute cinq instances sans rien démontrer de plus que les schémas et rôles séparés ; la décision est réversible, un schéma se déplace vers sa propre instance sans changer le code du service.
