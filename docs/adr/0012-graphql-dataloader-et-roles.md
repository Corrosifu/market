# 0012. Composer les lectures GraphQL avec DataLoader et les rôles Market

- Statut : accepté
- Date : 2026-12-03

## Contexte

Une vue peut réunir une liste d'objets et leurs données liées. Un résolveur qui charge séparément chaque relation produit une requête initiale suivie d'un appel par objet. De plus, une même relation peut exposer des informations différentes selon le rôle de l'appelant.

## Options étudiées

| Option | Avantages | Inconvénients |
| --- | --- | --- |
| Appeler les routes REST depuis le navigateur | Réutilise les contrats HTTP des services | Le navigateur doit enchaîner les lectures et joindre leurs résultats |
| GraphQL avec un chargement par objet | Résolveurs indépendants et composition côté API | Risque de lectures N+1 |
| GraphQL avec DataLoader par requête | Regroupe les lectures et réutilise un résultat déjà chargé pour le même appel | Demande un contrat de chargement en lot et un contexte d'accès explicite |

## Décision

Utiliser GraphQL pour les vues qui composent plusieurs lectures. DataLoader recueille les clés demandées par les résolveurs, regroupe les chargements compatibles et restitue un résultat par clé dans l'ordre demandé. Les chargeurs et leur cache vivent dans le contexte d'une seule requête GraphQL.

Les résolveurs appliquent la matrice des rôles de l'[ADR 0005](0005-modele-de-roles.md), avec les restrictions de propriété pour les ressources client. Les contrôles couvrent également les données demandées par une relation imbriquée. La vue client expose la disponibilité du produit et réserve les quantités de stock aux lecteurs internes.

## Conséquences

Le nombre d'appels de lecture dépend des lots nécessaires au lieu de croître à chaque objet d'une même relation. La durée de vie du cache borne la réutilisation des résultats au contexte d'identité de la requête. Toute nouvelle relation doit être examinée pour ses droits d'accès et son mode de chargement.

## Alternative écartée à citer à l'oral

Faire les jointures dans React reporterait la coordination et les erreurs partielles sur le navigateur. GraphQL compose les résultats côté API, avec des chargements groupés et la matrice d'accès commune.
