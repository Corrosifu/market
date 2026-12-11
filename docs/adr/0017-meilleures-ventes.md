# 0017. Meilleures ventes : classement public lu dans les commandes confirmées

- Statut : proposé
- Date : 2026-12-11

## Contexte

L'ADR 0015 (coupes de périmètre, rédigé sur la branche `adr-coupes`) avait retiré l'onglet « Meilleures ventes ». Le 11 décembre 2026, l'équipe a décidé de le construire en version minimale avant le gel du code du 13 décembre. Les ventes vivent dans `orders.order_lines` (service `order`). Le lakehouse (ADR 0004) contient aussi des ventes, mais l'interface ne le lit pas.

Deux contraintes de démonstration orientent la décision :

- l'onglet doit être visible **sans compte**, comme le catalogue public ;
- le jeu de démonstration v3.1 date de mai 2026 : une fenêtre calculée à partir de « maintenant » renverrait toujours une liste vide.

## Options étudiées

| Option | Avantages | Inconvénients |
|---|---|---|
| A. Requête SQL en lecture seule dans `order`, route `GET /v1/orders/best-sellers` | Aucune table ni migration ; données à jour ; réponse bornée | Charge la base transactionnelle (bornée par `limit` et `days`) ; une route publique de plus à la gateway |
| B. Zone gold du lakehouse | Cohérent avec l'architecture de données | Job, chemin de lecture et service à créer ; hors de portée avant le gel |
| C. Table d'agrégats alimentée par `OrderConfirmed` | Lecture rapide | Consommateur Kafka, rattrapage et migration à tester |
| D. Données fictives | Rapide | Fausse promesse (voir ADR 0015) |

Pour la fenêtre : relative à « maintenant » (honnête, mais vide sur le jeu de mai 2026) ou **ancrée sur la dernière commande confirmée** (le classement existe tant qu'une commande existe).

## Décision

Option A. `GET /v1/orders/best-sellers?limit=&days=` renvoie, pour les commandes `CONFIRMED`, les `limit` SKU les plus vendus (somme des quantités), départagés par SKU croissant. Bornes : `limit` 1 à 20 (10 par défaut), `days` 1 à 365 (30 par défaut) ; hors bornes : 422.

**Route publique.** La gateway expose cette route seule sans `auth_request` (`location =` exact, `GET` uniquement, en-têtes d'identité vidés avant l'amont, limitation de débit du seau public du catalogue). Toutes les autres routes de `order` restent derrière `auth_request` ; un test de la gateway le démontre (`/v1/orders`, `/v1/orders/{id}`, `/v1/orders/summary`, `/v1/orders/{id}/shipments`, et la variante à slash final répondent 401 sans jeton). La réponse ne contient aucune donnée personnelle : ni client, ni vendeur, ni prix, ni montant.

**Fenêtre ancrée.** La fenêtre de `days` jours se termine à la date de la **dernière commande confirmée** (ancre calculée en SQL), pas à l'instant de l'appel. **La date d'ancrage n'est pas exposée** : la réponse ne contient aucun `window_end`, pour ne pas publier la date de la dernière commande. Sans commande confirmée, `items` est vide : un classement vide reste une réponse normale (200).

**Titre.** `order` demande les titres au catalogue en un seul appel (`GET /v1/catalog/prices`, jeton de service, résilience existante). Si le catalogue est en panne ou ne connaît pas le SKU, `title` vaut `null` ; le classement n'échoue jamais à cause du catalogue.

**Données synthétiques.** Le drapeau `ORDER_DATA_IS_SYNTHETIC` (vrai par défaut) alimente `synthetic_data`, pour que l'interface affiche « données de démonstration ».

## Conséquences

- Le classement compte les commandes **confirmées**, pas les livrées : `order` ne connaît pas la livraison. Le chargeur du jeu v3.1 écrit toutes ses commandes avec le statut `CONFIRMED` et garde le statut historique dans `historical_status` : un classement sur ce jeu compte donc aussi des commandes historiquement annulées ou retournées.
- **Limite assumée : données synthétiques, un classement n'a pas de sens commercial.** Il reflète le générateur du jeu, pas des clients. À dire à l'oral et à afficher dans l'interface.
- La fenêtre ancrée rend la démonstration possible avec le jeu de mai 2026, mais « les 30 derniers jours » désigne alors les 30 jours précédant la dernière commande, pas les 30 derniers jours du calendrier. Sur une base vivante, où une commande récente existe, les deux définitions coïncident presque. C'est un choix de démonstration, qui reste interne : la réponse n'indique pas la date d'ancrage.
- Route publique : n'importe qui peut déclencher la requête ; elle est bornée (`limit` ≤ 20, `days` ≤ 365, un seul agrégat) et limitée en débit à la gateway. Pas de cache : chaque appel exécute la requête.
- Coupé : cache, classement par catégorie ou vendeur, tendances, classement sur valeur monétaire, zone gold, identifiant produit dans la réponse.
- Le statut reste « proposé » tant que l'équipe ne l'a pas passé à « accepté ». L'ADR 0015 doit être mis à jour (fonction reprise).

## Alternative écartée à citer à l'oral

« Pourquoi pas le lakehouse ? » Parce que l'interface lit les services, pas Delta ; relier les deux en deux jours aurait produit une démonstration fragile. La requête SQL est bornée et testable.

« Pourquoi ancrer la fenêtre sur la dernière commande ? » Parce que le jeu de démonstration date de mai 2026 ; une fenêtre relative à aujourd'hui afficherait un onglet vide. L'ancrage est volontairement interne : la date de la dernière commande n'est pas publiée.
