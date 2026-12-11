# 0013. Conserver React et construire MinIO depuis les sources

- Statut : accepté
- Date : 2026-12-03

## Contexte

L'interface réunit le catalogue public et l'espace interne, dont certains indicateurs arrivent en continu. L'équipe a choisi React le 28 novembre 2026 (voir l'[ADR 0006](0006-sse-fetch-event-source.md)). Le lakehouse et les photos du catalogue utilisent le stockage objet. Le projet MinIO est archivé en amont et sa disponibilité à long terme constitue une limite pour la pile.

## Options étudiées

| Option | Avantages | Inconvénients |
| --- | --- | --- |
| Conserver React | Réutilise l'interface et ses parcours déjà livrés | Conserve la chaîne de compilation et les dépendances npm |
| Repli Streamlit | Interface plus rapide à écrire en Python | Moins de maîtrise du rendu et du flux temps réel, parcours existants à reprendre |
| Construire MinIO depuis un tag épinglé | Conserve le comportement S3 déjà utilisé par Market | Demande de maintenir la construction et le suivi de sécurité |
| Migrer vers SeaweedFS ou Garage | Permet de sortir de la dépendance à MinIO | Demande une validation de compatibilité et la migration des objets |

## Décision

Conserver l'interface React livrée et son intégration SSE. La décision React figure dans l'[ADR 0006](0006-sse-fetch-event-source.md) sans scénario de repli pour l'interface. Le périmètre de l'interface est figé avant le rendu.

Construire MinIO depuis les sources d'un tag épinglé. Le lakehouse accède aux tables Delta via S3A (voir l'[ADR 0004](0004-lakehouse-delta.md)) et la passerelle sert les photos à la même origine selon l'[ADR 0007](0007-images-produits-minio.md).

## Conséquences

L'interface conserve ses parcours et ses dépendances actuels. Les parcours par rôle sont vérifiés lors des répétitions de la démonstration. Si le stockage des photos est indisponible, l'interface dispose de vignettes de repli.

SeaweedFS et Garage sont les deux candidats du plan B si MinIO ne peut plus être construit ou maintenu. Avant de basculer, vérifier l'écriture et la relecture des tables Delta via S3A, leur relecture par un client Delta indépendant, ainsi que l'import des images et les droits des compartiments. Le remplacement reste à qualifier avant toute migration.

## Alternative écartée à citer à l'oral

Basculer sur le repli Streamlit obligerait à reprendre les parcours déjà livrés si près du rendu. Migrer MinIO immédiatement ajouterait un changement de stockage au risque de la démonstration. La construction épinglée conserve la pile actuelle et le plan B explicite les vérifications nécessaires avant de la remplacer.
