# 0021. MongoDB pour le catalogue

- Statut : accepté
- Date : 2026-12-15

## Contexte

Le sujet demande une base non relationnelle pour des données semi-structurées. Le catalogue décrit des produits dont les attributs changent d'une catégorie à l'autre (taille et matière pour un vêtement, puissance pour un appareil, nombre de pages pour un livre), avec des vendeurs et des offres que l'on fait évoluer.

Cette décision rend explicite un choix déjà appliqué. Les décisions voisines sont l'[ADR 0020](0020-postgresql.md) (la base relationnelle), l'[ADR 0007](0007-images-produits-minio.md) (photos dans MinIO) et l'[ADR 0012](0012-graphql-dataloader-et-roles.md) (lectures GraphQL).

## Options étudiées

| Option | Avantages | Inconvénients |
|---|---|---|
| A. MongoDB, un schéma JSON par catégorie | Chaque catégorie porte ses propres attributs, contrôlés à l'écriture ; ajout d'un attribut sans migration | Deux moteurs à exploiter ; pas de transaction avec PostgreSQL |
| B. PostgreSQL avec une colonne `JSONB` | Une seule technologie | Le schéma de chaque catégorie n'est pas contrôlé par la base mais par le code ; le sujet attend une base non relationnelle |
| C. MongoDB et un moteur de recherche dédié | Recherche plus riche | Une brique de plus ; l'index texte de MongoDB suffit à la recherche du catalogue de la démonstration |

## Décision

Option A. Le catalogue (vendeurs, produits, offres) est dans MongoDB. Un schéma JSON par catégorie (`services/catalog/schemas`, 26 catégories) valide les attributs à l'écriture : une valeur hors schéma est refusée. Les index sont ceux de `services/catalog/src/market_catalog/adapters/mongo.py` : catégorie et identifiant pour la pagination, `sku` unique, texte sur le titre et la description pour la recherche. Le catalogue est exposé en REST et en GraphQL.

Le prix payé est lu dans le catalogue au moment de la commande, par un appel HTTP protégé par les mécanismes de l'[ADR 0009](0009-resilience-des-appels-http.md). Le catalogue ne partage aucune table avec les autres services.

## Conséquences

- L'ajout d'un attribut propre à une catégorie passe par le schéma JSON de la catégorie, sans migration ni arrêt.
- La recherche plein texte est celle d'un index texte (`default_language="none"`), pas d'un moteur de recherche : limite assumée.
- Instance unique sur ce poste ; la cible (ensemble de réplication) est décrite dans l'[ADR 0018](0018-haute-disponibilite.md), non réalisée.
- Un échec entre le catalogue et les commandes peut laisser un état intermédiaire jusqu'à la compensation de la saga ([ADR 0010](0010-saga-et-idempotence.md)) : c'est le coût de ne pas avoir de transaction répartie.

## Alternative écartée à citer à l'oral

« Pourquoi pas tout dans PostgreSQL avec du `JSONB` ? » Cela stockerait les attributs, mais la base ne contrôlerait pas le schéma de chaque catégorie, et le sujet attend une base non relationnelle justifiée. Inversement, mettre le stock dans MongoDB aurait fait perdre la garantie « jamais négatif » portée par la base elle-même.
