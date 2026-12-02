# 0005. Modèle de rôles Market

- Statut : accepté
- Date : 2026-11-29

## Contexte

Le professeur impose six rôles pour le site public et l’espace interne. Les comptes, les jetons et les scénarios des étapes S1 à S5 utilisent déjà trois rôles historiques. La décision s’applique à l’étape S6.

## Options étudiées

| Option | Avantages | Inconvénients |
|---|---|---|
| Ajouter les rôles et conserver les alias | Préserve les comptes et les jetons existants | Les gardes doivent reconnaître deux noms pour certains droits |
| Renommer les rôles historiques | Un seul nom par rôle | Implique de migrer les comptes et de coordonner la transition des jetons et des services |

## Décision

Les rôles du professeur sont ajoutés. Les groupes et la matrice des droits proviennent de `market_common.roles`. Le JWT RS256 garde la valeur exacte du rôle du compte.

| Rôle du professeur | Alias historique | Périmètre |
|---|---|---|
| `admin` | — | Administration, utilisateurs et matrice des droits |
| `catalog_manager` | `seller` | Écriture du catalogue et lecture de la vue d’ensemble |
| `analyst` | — | Lecture interne |
| `logistics` | `ops` | Lecture interne et gestion logistique |
| `customer` | `client` | Catalogue public (disponibilité sans quantité), commandes et expéditions propres |
| `service_account` | — | Jetons courts entre services, sans compte utilisateur ni connexion interactive |

La gateway vérifie les jetons. Chaque service décide des droits, y compris des restrictions de propriété. Le catalogue est lisible publiquement. La liste des utilisateurs est réservée à `admin` et expose uniquement l’identifiant, l’adresse électronique et le rôle.

Un client ne voit jamais la quantité en stock (décision de l'équipe du 1er décembre 2026, après un test grandeur nature) : le catalogue public expose seulement un niveau de disponibilité (`available`, `low`, `out_of_stock`), calculé avec le seuil `LOW_STOCK_THRESHOLD` (hypothèse, 5 par défaut). `GET /v1/inventory/{sku}` est réservé aux lecteurs internes, comme la liste.

## Conséquences

La migration conserve les valeurs existantes. Un retour à l’ancienne contrainte requiert le traitement préalable des comptes portant les nouveaux rôles. La restauration des comptes de démonstration est réservée à l’environnement local et utilise des identifiants stables.

### Écarts avec la maquette du professeur

- Les montants s’affichent en euros sans conversion. Les valeurs numériques du jeu de démonstration proviennent de montants en livres. Les champs `*_gbp`, la devise `GBP` des offres et le contrat `OrderConfirmed.v1` conservent leur format historique. Leur renommage pourra faire l’objet d’un lot protégé après S6.
- Les hubs remplacent les entrepôts. Leur seuil de saturation est configurable et fixé à 85 % par défaut (hypothèse, à confirmer avec l’encadrant). La maquette fixe son seuil à 90 %.
- Les chiffres de la vue d’ensemble sont calculés en SQL. Les commandes affichent un identifiant client pseudonymisé à la place du nom.
- Les colonnes de taux d’erreur et de débit par service relèvent de S7 avec Prometheus. Les alertes de panier abandonné et de fraude relèvent du lot B.
- La suppression est réservée aux produits jamais commandés. Une tentative de suppression d’un produit déjà commandé reçoit un 409 et invite à l’archiver.

## Alternative écartée à citer à l’oral

Le renommage direct aurait exigé une transition coordonnée des comptes, des jetons et des services. Les alias préservent leur compatibilité pendant l’ajout des nouveaux rôles.
