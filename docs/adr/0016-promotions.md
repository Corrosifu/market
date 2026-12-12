# 0016. Promotions : remise en pourcentage portée par l'offre

- Statut : proposé
- Date : 2026-12-11

## Contexte

Les promotions n'existaient pas : le prix est porté par l'offre (MongoDB, service `catalog`) et la saga ([ADR 0010](0010-saga-et-idempotence.md)) paie `Σ prix × quantité` lu dans le catalogue au moment de la création de la commande. Le 11 décembre 2026, l'équipe a décidé de construire l'onglet « Promotions » en version minimale avant le gel du code du 13 décembre. Contrainte centrale : le montant payé doit égaler le montant affiché.

## Options étudiées

| Option | Avantages | Inconvénients |
|---|---|---|
| A. Remise portée par l'offre, prix effectif calculé par le catalogue, lu par `order` via `/v1/catalog/prices` | `order` ne change pas ; une seule source du prix ; ajouts de champs compatibles | Le sens de `amount` change dans `/prices` et dans `price` (documenté) |
| B. `order` calcule la remise | Prix indépendant du catalogue | Deux endroits à tenir d'accord ; l'affichage peut diverger du paiement |
| C. Prix de l'offre réécrit puis restauré par une tâche planifiée | Aucun changement de lecture | Tâche à fiabiliser ; prix catalogue faussé ; aucune trace |
| D. Codes promo et cumuls | Plus proche d'une vraie boutique | Règles de cumul, plafonds, abus : hors de portée avant le gel |

## Décision

Option A.

- **Modèle.** L'offre GBP porte une sous-structure optionnelle `promotion` : `percent` (entier de 1 à 90), `starts_at`, `ends_at` (UTC, avec `ends_at > starts_at`). Une seule remise par offre, aucun cumul, aucun code promo. Une nouvelle écriture remplace la précédente.
- **Prix effectif.** Si `starts_at ≤ maintenant < ends_at` : `max(1, (prix_centimes × (100 − percent) + 50) // 100)` (arrondi à la moitié supérieure, plancher d'un centime) ; sinon le prix catalogue. Le calcul est fait côté serveur, à chaque lecture, avec un seul instant par requête. Aucune tâche planifiée : une remise expire d'elle-même.
- **Contrat.** `price.amount` (REST `ProductOut`, GraphQL `Price`) et `amount` de `GET /v1/catalog/prices` valent le **prix effectif**. Trois champs s'ajoutent : `list_amount` (prix catalogue), `discount_percent`, `promotion_ends_at` ; ils valent `null` sans remise en cours, et `amount` est alors inchangé. Les listes et fiches produit exposent donc la remise. Le paramètre `promoted=true` de `GET /v1/catalog/products` (REST) et `products(promoted: true)` (GraphQL) filtre côté serveur les produits actifs dont l'offre a une remise en cours à l'instant de la requête, triés par `discount_percent` décroissant puis par identifiant, avec la pagination `first` habituelle (50 au plus) ; il est incompatible avec `q`. Pour la démonstration, `GET /v1/catalog/products` liste d'abord les produits marqués `showcase` (champ interne, non exposé, posé par le chargeur depuis `data/demo/showcase.json`), puis ceux qui ont au moins une image, puis par identifiant ; `make demo-promotions` applique pendant 14 jours les remises `promo_percent` du même fichier (relancer refait la fenêtre à partir de maintenant).
- **Écriture.** `PUT /v1/catalog/products/{id}/promotion` (corps `{percent, starts_at, ends_at}`) et `DELETE /v1/catalog/products/{id}/promotion` (idempotent, 204). Réservées à `catalog_manager`, `seller` (alias) et `admin`.
- **Pas de contrôle de propriété.** Ces trois rôles sont des gestionnaires de catalogue globaux, choix de l'équipe documenté par l'[ADR 0005](0005-modele-de-roles.md) : un gestionnaire peut remiser n'importe quel produit, comme il peut déjà le modifier. Si ce choix change, la règle de propriété s'appliquera aux trois opérations d'écriture à la fois.
- **`order`.** Aucun changement de code : `HttpCatalog.prices` lit `amount`, qui est le prix effectif ; la ligne de commande fige ce prix (`unit_price_gbp`) et le paiement reçoit `Σ` de ces prix. Des tests de saga le démontrent.

## Conséquences

- Le montant payé égale le montant affiché par le catalogue au moment de la création de la commande ; test de saga à l'appui.
- **Remise expirée entre l'affichage et la commande.** Le client paie le prix du moment de la création, pas celui qu'il a vu. Aucun prix n'est réservé à l'affichage : c'est une limite assumée, testée (`test_expired_promotion_between_display_and_order_charges_the_price_at_creation`). Inversement, une remise qui démarre entre-temps profite au client.
- Une commande rejouée (même clé d'idempotence) garde le prix payé à l'origine, sans relire le catalogue.
- Le prix catalogue d'origine n'est pas conservé dans la commande : seule la ligne figée (prix effectif) l'est.
- Coupé : cumul, codes promo, remises par catégorie ou par vendeur, plafond et budget, remise en montant fixe, historique des prix (donc pas de mention du « prix le plus bas des 30 derniers jours », exigence de transparence réelle à citer comme limite), route dédiée de liste des seules promotions (remplacée par le filtre `promoted`), remises dans le jeu de démonstration (créées en direct avec un jeton `admin`).
- Le statut reste « proposé » tant que l'équipe ne l'a pas passé à « accepté ». L'ADR 0015 (coupes de périmètre) doit être mis à jour pour cette reprise.

## Alternative écartée à citer à l'oral

« Pourquoi ne pas calculer la remise dans `order` ? » Parce qu'une remise affichée par le catalogue et recalculée ailleurs finit par diverger ; avec une seule source, le prix payé est celui qui est affiché.
