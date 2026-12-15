# Mesures de performance (C2.4)

Mesures du 2026-12-15 sur un poste de développement (Windows 11, Docker Desktop, 16 processeurs logiques), pile complète en deux instances par service applicatif, une seule instance de PostgreSQL, MongoDB, Kafka et Spark. Le poste servait aussi à d'autres travaux pendant l'essai : les valeurs donnent un ordre de grandeur, pas une capacité garantie. Chaque mesure vient d'une seule exécution ; elle n'est pas répétée.

Le script est [`tests/load/mesure.js`](../../tests/load/mesure.js) (k6 1.6.1, image épinglée). Il envoie ses requêtes à la passerelle, comme un navigateur.

```sh
docker run --rm --network market_default --mount "type=bind,source=$PWD/tests/load,target=/tests/load,readonly" -e K6_EMAIL -e K6_PASSWORD grafana/k6:1.6.1 run /tests/load/mesure.js
```

Les commandes consomment du stock de `SKU-DEMO-1` : lancer `make seed` ensuite.

## Débit et latence par la passerelle

Trois scénarios qui se suivent (130 secondes en tout).

| Scénario | Charge demandée | Requêtes | Erreurs | Latence p50 | p95 | p99 | Seuil p95 |
|---|---|---:|---:|---:|---:|---:|---|
| Catalogue REST, 20 produits | 10 puis 25, 50 et 100 requêtes par seconde (3 paliers de 20 s) | 2 599 | 0 | 75 ms | 316 ms | 481 ms | 750 ms |
| Catalogue GraphQL, 20 produits | 25 requêtes par seconde pendant 20 s | 501 | 0 | 25 ms | 51 ms | 61 ms | 750 ms |
| Commande confirmée | 1 commande par seconde pendant 30 s, dont une sur trois avec refus de paiement simulé | 20 confirmées | 0 | 235 ms | 1,79 s | 2,32 s | 2 s |

Les 10 commandes avec refus de paiement ont été traitées (compensation de la saga) ; leur latence n'a pas de ligne séparée dans cette exécution.

Lecture :

- Le catalogue a tenu 100 requêtes par seconde sans erreur. Je n'ai pas cherché la limite : le palier le plus haut n'a pas saturé la pile.
- Le p95 du catalogue REST agrège les trois paliers, donc il ne décrit pas le palier de 100 requêtes par seconde seul.
- GraphQL est plus rapide que REST sur ce scénario, mais les deux requêtes ne sont pas identiques (GraphQL ne demande que trois champs).
- La commande passe par la saga (stock, paiement, confirmation) : sa latence p95 de 1,79 s est proche du seuil de 2 s fixé pour ce test. Ce sont des seuils de test, pas des engagements ; les objectifs affichés dans l'onglet Observabilité (p95 de 1 s) sont des **hypothèses** de démonstration et ne s'appliquent pas à ce scénario de charge.

## Plans de requête

Les index de la livraison sont mesurés dans [explain-delivery.md](../database/explain-delivery.md), sur 100 000 expéditions : lecture des places tenues par un hub, 9,458 ms avant l'index, 0,155 ms après (2 223 blocs lus avant, 82 après) ; seconde requête, 27,844 ms avant, 0,143 ms après. Mesure du 2026-11-24, à ne pas confondre avec la charge ci-dessus.

## Index du catalogue MongoDB : avant et après

Mesure du 2026-12-16, faite sur une **copie** de la collection `products` (base temporaire supprimée ensuite), avec `explain("executionStats")`, médiane de 7 exécutions. « Avant » : aucun index hors `_id`. « Après » : les index du dépôt, `{category, _id}` et l'index texte `{title, description}` (`default_language="none"`). Deux tailles : le catalogue réel (4 933 produits) et un jeu multiplié par vingt (98 660 documents, copies synthétiques, sans lien avec les données de démonstration).

| Requête | Taille | Avant (examinés, plan, durée) | Après (examinés, plan, durée) |
|---|---|---|---|
| Recherche du mot « casque » | 4 933 | 4 933 documents, parcours complet, 3 ms | 46 clés, index texte, < 1 ms |
| Recherche du mot « casque » | 98 660 | 98 660 documents, parcours complet, 57 ms | 920 clés, index texte, 3 ms |
| Liste d'une petite catégorie (43 produits), 24 premiers par `_id` | 4 933 | 2 494 documents, balayage de l'index `_id`, 2 ms | 24 documents, index `{category, _id}`, < 1 ms |
| Liste d'une petite catégorie, 24 premiers par `_id` | 98 660 | 2 364 documents, balayage de l'index `_id`, 2 ms | 24 documents, index `{category, _id}`, < 1 ms |

Limites de cette mesure :
- L'état « avant » de la recherche utilise une expression régulière insensible à la casse, car `$text` exige l'index texte : les deux requêtes ne sont pas strictement équivalentes (63 résultats contre 46 sur 4 933 produits, la première cherchant une sous-chaîne).
- Aux tailles réelles, les durées sont de l'ordre de la milliseconde : le gain visible est le **nombre de documents examinés**, qui passe de la taille de la collection à quelques dizaines. Le jeu multiplié par vingt est là pour montrer la tendance, pas pour prédire un volume réel.
- Une seule exécution de la procédure, sur un poste partagé.

## Streaming : de la rafale à l'alerte

> Depuis le 2026-12-15, le seuil par défaut est de 90 % (hypothèse) : la rafale de démonstration passe à `--occupancy 0.95` (285 événements pour 300 places). La mesure ci-dessous date de l'ancien réglage (270 événements, seuil de 85 %) et n'a pas été refaite avec le nouveau.

Mesure du 2026-12-15, hub `HUB-LOC-1` de 300 places, rafale `hub-burst` de 270 événements (occupation de 90 %, seuil de 85 %, **hypothèse**), pile avec le profil `stream`. Mesuré en interrogeant `GET /v1/hubs/HUB-LOC-1` toutes les 3 secondes.

| Étape | Durée |
|---|---:|
| Commande `docker compose run --rm simulator --scenario hub-burst …` | 7 s |
| Fin de la commande jusqu'à `SATURATED` | 11 s |
| Total depuis le lancement | 18 s |

Un lot Spark de 270 lignes a pris 17 s dans le premier essai (journal `stream_progress`) ; la durée d'un lot dépend de l'état de la machine.

## Ce que ces mesures ne montrent pas

- Une capacité maximale : la charge n'a pas été augmentée jusqu'à l'échec.
- Le comportement sous charge pendant la panne d'une instance.
- Le débit de Spark au-delà d'une rafale de 270 événements, ni le lakehouse (batch) : aucune mesure de durée du `make pipeline` n'est consignée ici.
- Des résultats reproductibles à la milliseconde près : une seule exécution, sur un poste partagé.
