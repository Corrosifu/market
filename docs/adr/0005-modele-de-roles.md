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
| `catalog_manager` | `seller` | Écriture de tout le catalogue (gestionnaire global, voir ci-dessous) et lecture de la vue d’ensemble |
| `analyst` | — | Lecture interne |
| `logistics` | `ops` | Lecture interne et gestion logistique |
| `customer` | `client` | Catalogue public (disponibilité sans quantité), commandes et expéditions propres |
| `service_account` | — | Jetons courts entre services, sans compte utilisateur ni connexion interactive |

La gateway vérifie les jetons. Chaque service décide des droits, y compris des restrictions de propriété. Le catalogue est lisible publiquement. La liste des utilisateurs est réservée à `admin` et expose uniquement l’identifiant, l’adresse électronique et le rôle.

Un client ne voit jamais la quantité en stock (décision de l'équipe du 1er décembre 2026, après un test grandeur nature) : le catalogue public expose seulement un niveau de disponibilité (`available`, `low`, `out_of_stock`), calculé avec le seuil `LOW_STOCK_THRESHOLD` (hypothèse, 5 par défaut). `GET /v1/inventory/{sku}` est réservé aux lecteurs internes, comme la liste.

### Frontière de confiance et métriques internes

Les services font confiance à `X-User-Id` et `X-User-Role` uniquement sur le réseau Docker interne. Sur les routes protégées, la passerelle remplace les valeurs reçues par celles issues de la vérification du jeton. Ces en-têtes `X-User-*` restent internes et la passerelle ne les expose jamais au client. Limite : tous les conteneurs partagent le même réseau Docker, donc la confiance suppose qu’aucun conteneur non fiable n’y tourne. Rien ne l’isole aujourd’hui : séparer un réseau applicatif d’un réseau d’observabilité, ou faire vérifier l’identité entre services, est un durcissement ultérieur.

`GET /metrics` est une exception technique au préfixe `/v1`. Prometheus y accède sans authentification sur le réseau Docker interne. Le point d’accès est hors OpenAPI et la passerelle répond 404.

### Gestionnaire de catalogue global, sans contrôle de propriété (amendement du 2026-12-11)

Décision de l'équipe : dans Market, `catalog_manager` (et son alias `seller`) est un gestionnaire de catalogue **global**. Il peut modifier, archiver, restaurer ou supprimer n'importe quel produit, par REST comme par GraphQL, quel que soit le vendeur qui l'a créé. Aucun contrôle de propriété par `seller_id` n'est appliqué sur les produits. Le `seller_id` d'un produit est l'identifiant de l'appelant à la création ; il sert à l'attribution des ventes et à l'inventaire, pas au contrôle d'accès. Seule la suppression d'un produit déjà commandé reste refusée (409, voir plus bas).

C'est un **choix documenté et une limite assumée**, adaptés à une jeune entreprise dont les rédacteurs du catalogue sont de confiance. Nous ne le présentons pas comme un cloisonnement par vendeur : il n'y en a pas. Les deux comptes de démonstration `catalog_manager` et `seller` ont les mêmes droits, et le test S6 ne les fait écrire que depuis un même compte.

Ce qu'il faudrait pour un cloisonnement par vendeur (non fait, estimation de l'équipe, non mesurée) : comparer `product.seller_id` à l'identité de l'appelant (le `sub` du jeton), sauf pour `admin`, dans les cas d'usage du catalogue (`update`, `archive`, `restore`, `delete`, donc REST et GraphQL en même temps) ; répondre 404 plutôt que 403 pour ne pas révéler l'existence ; ajouter des tests avec deux rédacteurs différents ; décider du sort des comptes déjà existants qui partagent un catalogue. Le correctif est localisé dans le service catalogue, mais il change le sens du rôle : c'est l'évolution naturelle d'une plateforme multi-vendeurs.

### Limites assumées de l'autorisation

- **Services internes sans contrôle de rôle.** Les créations de réservation (`inventory`), de paiement (`payment`) et d'expédition (`delivery`) n'inspectent pas `X-User-Role`. Elles sont protégées par la gateway, qui répond 404 sur ces chemins, et par le réseau Docker (aucun port de service n'est publié sur l'hôte). Un conteneur compromis, ou une erreur de routage future, pourrait les appeler sans identité. Durcissement possible : exiger `service_account` sur ces trois routes.
- **Flux temps réel (SSE).** Le droit de lire le flux du tableau de bord est contrôlé à l'ouverture seulement. Le serveur ferme le flux après 600 secondes (valeur configurable `dashboard_sse_max_seconds`) et le jeton dure 15 minutes ; un flux ouvert juste avant l'expiration du jeton peut donc continuer jusqu'à environ 10 minutes de plus. À la reconnexion, un jeton expiré reçoit 401. Il n'y a pas de révocation de jeton : un rôle retiré reste valable jusqu'à l'expiration du jeton.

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
