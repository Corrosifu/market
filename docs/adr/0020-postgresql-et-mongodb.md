# 0020. PostgreSQL pour les données transactionnelles, MongoDB pour le catalogue

- Statut : accepté
- Date : 2026-12-15

## Contexte

Le sujet demande une base relationnelle et une base non relationnelle. Les données de Market n'ont pas toutes la même forme :

- les commandes, le stock, les paiements, les comptes et les expéditions sont des données structurées qui doivent rester cohérentes quand plusieurs requêtes se croisent : un stock ne descend jamais sous zéro, une commande n'est créée qu'une fois, un colis n'occupe qu'une place ;
- le catalogue décrit des produits dont les attributs changent d'une catégorie à l'autre (taille et matière pour un vêtement, puissance pour un appareil, nombre de pages pour un livre) et que les vendeurs, avec leurs offres, font évoluer sans cesse.

Cette décision rend explicite un choix déjà appliqué dans le code et la configuration. Les décisions voisines sont l'[ADR 0010](0010-saga-et-idempotence.md) (saga et idempotence, dans PostgreSQL), l'[ADR 0002](0002-occupation-des-hubs.md) (places des hubs, affectation atomique en SQL) et l'[ADR 0007](0007-images-produits-minio.md) (photos dans MinIO).

## Options étudiées

| Option | Avantages | Inconvénients |
|---|---|---|
| A. PostgreSQL pour tout, y compris le catalogue en colonnes `JSONB` | Une seule technologie à exploiter ; transactions entre catalogue et commandes | Pas de schéma par catégorie contrôlé par la base : la validation passe dans le code ; la demande d'une base non relationnelle n'est pas satisfaite |
| B. MongoDB pour tout | Une seule technologie ; documents souples | Pas de contrainte `CHECK` ni de transaction entre tables pour le stock et la saga ; l'unicité des clés d'idempotence et l'affectation atomique d'un hub sont plus simples et plus sûres en SQL |
| C. PostgreSQL pour le transactionnel, MongoDB pour le catalogue | Chaque donnée dans le moteur adapté ; contraintes en base pour le stock, schéma par catégorie pour les produits | Deux technologies à exploiter ; pas de transaction entre les deux bases (la saga compense à la place) |

## Décision

Option C.

**PostgreSQL**, une seule instance, six schémas et six rôles : `auth`, `orders`, `inventory`, `payment`, `delivery` et `realtime` (voir `infra/postgres/init/01-schemas.sh`). Chaque service se connecte avec son rôle et son `search_path` ; `public` est fermé à tous. Les migrations sont versionnées avec Alembic. Les règles métier qui ne doivent jamais être violées sont des contraintes de la base : `stock_available_nonnegative` et `stock_reserved_nonnegative` pour le stock, clés d'unicité pour l'idempotence, table d'outbox pour les événements des commandes, affectation d'un hub par une requête SQL atomique.

**MongoDB**, le catalogue (vendeurs, produits, offres). Un schéma JSON par catégorie (`services/catalog/schemas`, 26 catégories) valide les attributs à l'écriture ; une valeur hors schéma est refusée. Les index sont ceux de `services/catalog/src/market_catalog/adapters/mongo.py` : catégorie et identifiant pour la pagination, `sku` unique, texte sur le titre et la description pour la recherche.

**Frontière entre les deux.** Un service possède sa base et aucun autre service n'y accède. Le prix lu au moment de la commande vient du catalogue, par un appel HTTP protégé par les mécanismes de l'[ADR 0009](0009-resilience-des-appels-http.md). Comme il n'y a pas de transaction entre MongoDB et PostgreSQL, la cohérence passe par la saga et ses compensations (ADR 0010), pas par un commit commun.

## Conséquences

- Le jury voit une base relationnelle (contraintes, schémas, rôles, plans de requête dans `docs/database/explain-delivery.md`) et une base non relationnelle (schémas par catégorie, recherche plein texte) qui répondent chacune à un besoin précis.
- Deux moteurs à surveiller, sauvegarder et mettre à jour. Sur ce poste, chacun tourne en instance unique ; la cible de production (réplique PostgreSQL avec bascule, ensemble de réplication MongoDB) est décrite dans l'[ADR 0018](0018-haute-disponibilite.md), non réalisée.
- L'ajout d'un attribut propre à une catégorie ne demande ni migration ni arrêt : il passe par le schéma JSON de la catégorie.
- La recherche plein texte de MongoDB est celle d'un index texte (`default_language="none"`), pas d'un moteur de recherche dédié : limite assumée.
- Un échec entre deux services peut laisser un état intermédiaire jusqu'à la compensation de la saga ; c'est le coût de ne pas avoir de transaction répartie.

## Alternative écartée à citer à l'oral

« Pourquoi pas tout dans PostgreSQL avec du `JSONB` ? » Cela marcherait pour stocker les attributs, mais la base ne contrôlerait pas le schéma de chaque catégorie, et le sujet attend une base non relationnelle justifiée. À l'inverse, mettre le stock dans MongoDB aurait fait perdre la garantie « jamais négatif » portée par la base elle-même.
