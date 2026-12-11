# 0015. Fonctionnalités non construites avant le gel du code

- Statut : proposé
- Date : 2026-12-11

## Contexte

Le code est gelé le 13 décembre 2026 et le rendu a lieu le 17. Le 11 décembre 2026, l'équipe a décidé de ne pas construire plusieurs fonctionnalités d'une marketplace classique (tableau de bord vendeur, liste de souhaits, avis), ni de reprendre celles que l'étape S9 a coupées. Les onglets « Promotions » et « Meilleures ventes », d'abord inscrits dans cette liste, ont été **réintégrés le même jour** : l'équipe a décidé de les construire les 11 et 12 décembre, avant le gel (voir ci-dessous). Jusqu'ici, seul l'[ADR 0001](0001-jeu-de-donnees-de-demonstration.md) évoque l'idée en passant et le cahier des charges de l'étape S9 (sur la branche `orch/S9`) liste les coupes de S9 ; aucun document destiné au jury ne les réunit. Cet ADR les consigne pour qu'une absence soit lue comme un choix et non comme un oubli.

État du dépôt à la rédaction (`origin/main`, vérifié par recherche dans `frontend/`, `services/`, `contracts/` et `docs/`) : aucune des fonctions restant coupées n'a de code, de contrat OpenAPI ou GraphQL, de table, de collection ni d'ADR. Le site public compte quatre pages (catalogue, produit, panier, commandes) plus la connexion et les crédits ; l'espace interne compte six onglets (matrice des exigences du dépôt, exigence `REQ-UI-TABS`).

La promesse de livraison (S9, ADR 0014, « Enregistrer la promesse de livraison et la réviser sur saturation ») a le statut **proposé, en cours de fusion** : l'ADR n'est pour l'instant que sur la branche `orch/S9` (PR 89). Son fichier n'existe donc pas encore sur `main` ; **au moment de la fusion, remplacer la mention par un lien relatif `[ADR 0014](0014-promesse-de-livraison.md)`**. Elle est livrée en version minimale ; ses coupes sont décrites ci-dessous parce qu'elles obéissent au même raisonnement.

Les limites d'infrastructure déjà connues ne sont pas reprises ici : Kafka à un seul broker (voir l'[ADR 0003](0003-saturation-des-hubs.md)) et MinIO archivé en amont (voir les [ADR 0007](0007-images-produits-minio.md) et [0013](0013-react-et-minio-compile.md)).

### Promotions et meilleures ventes : construites

Estimées d'abord à 3 à 5 jours (promotions) et 2 à 3 jours (meilleures ventes), ces deux fonctions sont finalement construites, en version réduite, les 11 et 12 décembre. Leurs décisions sont consignées à part : ADR 0016 (promotions) et ADR 0017 (meilleures ventes), **proposés, en cours de rédaction** au moment où cet ADR est écrit ; ils n'existent pas encore sur `main`, et ces mentions deviendront des liens relatifs à leur fusion. Cet ADR ne décrit donc ni leur périmètre ni leur contenu. Le temps est le facteur déterminant : le gel du 13 décembre laisse peu de marge, et ce choix se fait au détriment d'autres travaux (documentation, répétitions) ; c'est un arbitrage assumé, pas un oubli.

## Options étudiées

Le tableau porte sur les fonctions qui restent coupées.

| Option | Avantages | Inconvénients |
|---|---|---|
| A. Tout construire avant le 13 décembre | Vitrine plus proche d'une vraie marketplace ; retenue seulement pour les promotions et les meilleures ventes | Aucune de ces fonctions n'a de backend, de contrat ni d'ADR ; plusieurs toucheraient la saga de commande ou l'authentification, stabilisées et testées (ADR 0010, 0011) ; le temps restant va à la qualité du rendu |
| B. Construire une façade (pages remplies de fausses données) | Interface « complète » | Fausse promesse faite au jury, contraire à la ligne du dépôt (données synthétiques toujours signalées) |
| C. Couper, tracer et dire franchement | Périmètre tenable, reprise documentée | Interface moins riche ; certaines questions du jury recevront « non fait, voici ce qu'il faudrait » |

## Décision

**Option C** pour les fonctions ci-dessous, décision de l'équipe du 11 décembre 2026. Elles ne sont pas construites. Les coûts de reprise sont des **estimations de l'équipe, non mesurées** (hypothèses) : travail d'une personne qui connaît le dépôt, tests et ADR compris.

### Vitrine et espace vendeur (restent coupés)

| Fonction | Ce que c'était | Pourquoi coupée | Pour la faire | Reprise (hypothèse) |
|---|---|---|---|---|
| **Tableau de bord vendeur** | Vue par vendeur : ventes, stock, expéditions | L'[ADR 0005](0005-modele-de-roles.md) ne donne aucun périmètre « mes données » : `seller` est l'alias de `catalog_manager`, avec la vue d'ensemble globale. Un filtre par vendeur exige un identifiant de vendeur sur le compte et dans le jeton | Lien compte → vendeur dans `auth` ; claim dans le JWT (ADR 0011) ; filtres par vendeur dans `dashboard_api`, `inventory`, `delivery` ; tests de cloisonnement ; onglet | 5 à 8 jours (la plus lourde : elle traverse l'authentification) |
| **Liste de souhaits** | Mise de côté de produits par un client | Aucune table ni contrat ; sans lien avec les exigences du sujet | Table propriétaire (schéma et rôle SQL par service, `REQ-SQL-ISOLATION`) ; accès réservé au propriétaire ; interface | 1 à 2 jours |
| **Avis** | Notes et commentaires sur un produit | Aucun modèle ; exige une règle (qui peut noter), de la modération et un traitement des données personnelles | Collection ou table ; lien avec une commande livrée ; modération ; pseudonymisation (cohérente avec l'ADR 0001) ; agrégat de note ; ADR ; interface | 4 à 6 jours |

Raisons communes : aucune n'est exigée par le sujet (matrice des exigences du dépôt) ; aucune n'a de backend, de contrat ni d'ADR au 11 décembre ; plusieurs touchent la saga ou l'authentification, que le gel du 13 décembre ne laisse pas rouvrir sans risque de régression ; le temps restant sert à la CI, à la documentation et aux répétitions.

### Coupes de l'étape S9 (promesse de livraison)

Source : cahier des charges de l'étape S9, section « Ce qui est coupé », et ADR 0014 (proposé, en cours de fusion).

| Fonction | Pourquoi coupée | Pour la faire |
|---|---|---|
| **Taux de promesses tenues** par hub et par vendeur | La promesse n'enregistre pas l'issue ; la fenêtre unique rend le taux peu informatif ; colis synthétiques | Comparer la livraison réelle à la dernière version de la promesse ; agrégat par hub et vendeur ; publication. **Réserve** : sur données synthétiques, le taux mesure le générateur, pas des transporteurs |
| **Recalibrage** (p90 vers p95) | Aucun critère de décision ; p50 et p90 sont des hypothèses mesurées une fois | Règle de recalcul (fréquence, base glissante) ; paramètres versionnés ; ne jamais réécrire les promesses passées |
| **Backtest** Spark | Demande un historique avec vérité terrain ; le jeu est synthétique | Job Spark rejouant les promesses sur l'historique ; rapport de qualité ; mêmes réserves |
| **Fenêtres par hub, transporteur ou vendeur** | Coupées le 5 décembre. Sur le jeu v3.1, la médiane par hub va de 57 h à 110 h (HUB_SYN_04) : la fenêtre unique est **trop optimiste pour HUB_SYN_04** | Estimation par groupe avec taille minimale de base (`basis_n`) ; repli sur la fenêtre globale ; à refaire si le jeu change |

Restent aussi coupés en S9 : le calcul rétroactif pour les colis importés, la poussée SSE de la révision, la version « retour à la normale » quand un hub rouvre, tout nouvel événement Kafka.

### Ce qui reste visible

- Les fonctions restant coupées n'ont **aucune** page, route ni donnée affichée dans `origin/main` à la date de rédaction. Rien n'y est simulé.
- Les onglets « Promotions » et « Meilleures ventes » sont construits (ADR 0016 et 0017, proposés, en cours) ; la page d'attente provisoire du travail front n'est plus d'actualité.
- La promesse de livraison reste visible, avec ses limites (ADR 0014).

## Conséquences

- Le dossier et la soutenance présentent les fonctions restant coupées comme **non réalisées, par décision**, jamais comme prévues ou « en cours ».
- Aucun test ne vérifie ces absences. Si un onglet ou une route correspondant apparaît avant le gel, cet ADR doit être mis à jour, comme pour les deux onglets réintégrés.
- Les estimations de reprise sont des hypothèses ; elles ne remplacent ni un chiffrage ni l'ADR de la fonction le jour où elle sera décidée.
- Dépendances de fait : tableau de bord vendeur → authentification (ADR 0005, 0011) ; avis → catalogue et lecture des commandes (ADR 0010). Le tableau de bord vendeur reste aussi coupé parce que l'ADR 0005 fait de `seller` un gestionnaire de catalogue global, sans périmètre « mes données ».
- Le statut reste « proposé » tant que l'équipe ne l'a pas passé à « accepté ».
- Il n'existe pas d'index des ADR : `docs/adr/` fait foi.

## Alternative écartée à citer à l'oral

« Pourquoi pas un tableau de bord vendeur avec quelques chiffres pour faire vivant ? » Parce que nos rôles ne portent pas de périmètre par vendeur (ADR 0005) et que nos données sont synthétiques et déclarées comme telles ; une vue « mes ventes » sans filtre réel serait un faux. Nous préférons une fonction absente et documentée à une fonction présente et fausse.
