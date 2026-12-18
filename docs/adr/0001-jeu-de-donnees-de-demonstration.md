# 0001. Jeu de données de démonstration (paquet Market v3)

- Statut : accepté
- Date : 2026-11-14

## Contexte

Market n'a aucun volume de données : les données de départ ne contiennent que les fixtures dont les tests de la pile ont besoin (comptes `*@market.test`, `SKU-DEMO-1`, `SKU-LAST-1`, `SKU-SELLER-A-1`, `SKU-SELLER-B-1`, `HUB-TEST-10`). Les tests les rétablissent à répétition : elles doivent rester petites, rapides et idempotentes.

Le lakehouse (S5), les tableaux de bord (S6) et la démonstration ont besoin d'un volume crédible, multi-catégories et multi-vendeurs. Un paquet autonome a été retenu : `Market_English_v3.zip` (43,8 Mo, 287 Mo décompressé, SHA-256 `f7c08623b9987bcf8f017daf6d3b0a25bc5131dbc9db6c655854724afef205fc`, bibliothèque standard Python seule).

Ce qui est réel et ce qui ne l'est pas :
- **Réel** (UCI Online Retail II, Chen 2012, https://doi.org/10.24432/C5CG6D, licence CC BY 4.0) : regroupements de factures, noms de produits, quantités, prix unitaires et dates d'origine de 4 136 commandes d'un grossiste britannique d'articles cadeaux. Ce n'est pas une marketplace.
- **Synthétique**, et marqué comme tel sur chaque ligne (`provenance_kind`) : 12 000 commandes `synthetic_order`, 15 des 26 catégories et leurs produits, 60 vendeurs, offres, stock, réservations, paiements, hubs, colis, événements de livraison, bruit d'arrivée et scénario de saturation.
- Les identifiants clients réels sont **pseudonymisés**, pas anonymes. Courriels en `example.invalid`, adresses explicitement fictives.

Volumes : 4 919 produits, 7 406 offres (1 à 3 par produit), 16 136 commandes, 50 919 lignes, 44 986 colis, 375 549 événements canoniques et un flux bruité de 383 177 messages, 8 hubs de 300 colis. Pic d'occupation : `HUB_SYN_01` à 0,92 au point de contrôle du 2026-05-31 12:00 ; les sept autres hubs plafonnent vers 0,2.

Le paquet n'a jamais été importé dans PostgreSQL, MongoDB ou Delta. Sa version 3 est reconstruite à partir de l'extrait brut du paquet v2 (empreinte épinglée), pas du classeur UCI officiel.

## Options étudiées
| Option | Avantages | Inconvénients |
|---|---|---|
| A. Générer nous-mêmes des données entièrement synthétiques | Maîtrise totale, aucun téléchargement | Temps de développement avant le gel du 13 décembre ; aucune donnée réelle à montrer |
| B. Paquet v3, téléchargé et chargé par commande séparée de `make seed` | Volume et provenance documentés, réel et synthétique distingués, bibliothèque standard seule | Téléchargement de 43,8 Mo ; correspondance avec notre modèle à écrire étape par étape |
| C. Classeur UCI brut | Source officielle | Pas de vendeurs, d'offres, de hubs ni de colis : tout le modèle marketplace serait à inventer |
| D. Versionner les données dans le dépôt | Aucun téléchargement | 287 Mo dans Git ; données dans le dépôt public |

## Décision

**Option B**, avec ces règles. Les commandes et fichiers cités ci-dessous (`make seed` et ses données de départ, `make fetch-data`, `make load-demo`, `data/demo/manifest.json`) sont **à livrer** avec les services concernés (étapes S1 à S5) : à la date de cette décision, ils n'existaient pas encore. `make seed`, `make fetch-data`, `make load-demo` et `data/demo/manifest.json` sont livrés en S1 pour le catalogue ; les chargeurs des commandes, du stock, des livraisons et du lakehouse suivent en S2 à S5.

1. **Deux jeux distincts.** `make seed` reste le jeu de fixtures des tests, inchangé. Le jeu de démonstration se charge par `make load-demo PROFILE=ci|demo`, avec des identifiants qui ne recouvrent jamais ceux des fixtures (`PRD_…`, `SELLER_SYN_…`, `OFFER_SYN_…`, `ORD_…`, `SHIP_SYN_…`, `HUB_SYN_…`). Aucun test existant ne dépend du jeu de démonstration.
2. **Archive épinglée.** Le zip est versionné dans `data/demo/dataset/` et publié aussi comme asset de release du dépôt public `market` (tag `dataset-v3.1`). `make fetch-data` utilise l'archive du dépôt (clé `bundled` du manifeste) ou, à défaut, la télécharge, vérifie le SHA-256 épinglé dans `data/demo/manifest.json`, l'extrait dans un cache ignoré par Git, puis lance le `verify.py` du paquet, seulement après le contrôle d'empreinte. Bibliothèque standard seule.
3. **Scripts du paquet non intégrés.** `generate.py`, `catalog_syn.py`, `source_tools.py`, `verify.py` et `replay.py` restent dans le zip, qui garde ainsi sa provenance. Le dépôt contient seulement notre chargeur.
4. **Profils.** `demo` charge le paquet entier, 12 000 commandes synthétiques comprises (volume, 26 catégories vendues). `ci` charge un sous-ensemble déterministe d'environ 300 commandes, fermé sur les clés étrangères (vendeurs, produits, offres, colis et événements des commandes retenues). Pas de repli entièrement synthétique : le générateur exige le paquet v2. Si le zip est indisponible, la démonstration tourne sur les fixtures et le simulateur, avec un message explicite.
5. **Chargement sans dépendance nouvelle.** PostgreSQL par `\copy` dans le conteneur `postgres` ; MongoDB par `mongoimport` (présent dans l'image `mongo:7.0.18`). Le chargement est idempotent : relancé, il ne crée aucun doublon.
6. **Import, pas opération métier.** Les commandes historiques sont chargées dans leur état final : elles ne passent ni par la Saga ni par l'outbox et ne publient aucun événement. Le flux temps réel de la démonstration vient du simulateur, qui sait rejouer `event_deliveries` avec un facteur d'accélération. La saturation en direct reste portée par le simulateur de S4.
7. **Provenance conservée** : une colonne (ou un champ) `provenance_kind` sur chaque table chargée, pour distinguer réel et synthétique.

Correspondance avec le modèle Market :

| Paquet | Market | Étape |
|---|---|---|
| `sellers.csv`, `products.jsonl`, `offers.csv`, `schemas/product_*.schema.json` | MongoDB `sellers`, `products`, `offers` ; schémas convertis dans `services/catalog/schemas/<categorie>.json` | S1 |
| `orders.csv`, `order_items.csv`, `payments.csv` | `orders.orders`, `orders.order_lines`, schéma `payment` | S2 |
| `inventory.csv`, `stock_reservations.csv`, `inventory_movements.csv` | `inventory.stock` (`sku` = `offer_id`), réservations, mouvements | S2 |
| `hubs.csv`, `carriers.csv`, `shipments.csv`, `shipment_items.csv`, `delivery_events.csv` | schéma `delivery` | S3 |
| `event_deliveries.csv` | rejeu par le simulateur | S3 |
| `raw/transactions.csv` et tables | zone `raw` du lakehouse | S5 |

Écarts traités explicitement :
- `RETURN_PROCESSED` (1 327 événements) n'est pas un statut Market : il n'est pas chargé dans `delivery`, il reste en zone raw. Aucun statut n'est ajouté.
- Les données contiennent `FAILED_ATTEMPT → AT_HUB` (4 778) et `OUT_FOR_DELIVERY → RETURNED` (1 327) : la machine à états de S3 doit les accepter.
- Horodatages sans fuseau : chargés comme UTC (**hypothèse**).
- Devise GBP conservée telle quelle, sans conversion.
- `SHA256SUMS` du paquet écrit ses chemins avec des `\` (paquet produit sous Windows) : le `verify.py` d'origine échoue sous macOS et Linux. Le chargeur réécrit seulement les séparateurs de cet index dans la copie extraite, après le contrôle du SHA-256 du ZIP et en refusant tout chemin absolu, `..` ou `:`, puis lance `verify.py` tel quel. Le contrôle reste équivalent : les 63 empreintes ne changent pas, l'index n'est pas lui-même haché et le ZIP épinglé reste l'ancre d'intégrité. Aucun paquet corrigé n'est publié (décision du 2026-11-19).
- Les huit hubs du paquet n'ont pas de hiérarchie : ils sont chargés comme hubs locaux, en plus des hubs de démarrage de S3. Leur capacité (300 colis) est une donnée du paquet ; le seuil de 85 % reste une **hypothèse** lue de la configuration.
- `customer_id` du paquet, déjà pseudonymisé à la source, reste une donnée personnelle indirecte : il est re-pseudonymisé (HMAC-SHA256, `PSEUDONYMIZATION_KEY`) dès staging, comme `customer_pseudo_id`.

## Conséquences

- Un chargeur par étape, chacun après les migrations de son service ; un test d'intégration par chargeur (« chargement `ci` idempotent, comptes conformes au manifeste »).
- Prévu : la CI d'intégration téléchargera le zip (cache des Actions) pour charger le profil `ci` ; elle ne chargera jamais le profil `demo`. Ce n'est pas encore en place à la fin de S1.
- Le README public cite la source UCI et la licence CC BY 4.0, et dit ce qui est synthétique.
- Le vocabulaire est imposé : « pseudonymisé », jamais « anonyme » ; « synthétique » pour tout ce qui n'est pas observé.
- Limites : un seul hub saturé dans le jeu ; source britannique d'articles cadeaux, pas une marketplace ; produits synthétiques peu variés ; v3 non reconstruite depuis le classeur UCI officiel.

## Alternative écartée

Charger le volume avec les données de départ : les tests de la pile rétablissent ces données à répétition, et leurs fixtures rares (dernier article, hub de capacité 10) seraient noyées dans 16 000 commandes. Séparer fixtures et démonstration garde des tests rapides et déterministes.

## Amendement du 2026-12-06 : paquet v3.1 (délais variés, français)

- Statut : **accepté** le 2026-12-06 (plan validé par l'équipe avant toute mesure ; résultat ci-dessous).

### Pourquoi

Un audit en lecture seule du paquet v3 (5 décembre) a montré que le jeu est conforme à l'énoncé mais pauvre pour la démonstration : un seul transporteur (`CARRIER_SYN_01`), p50 de 2,33 j et p90 de 5,29 j identiques sur les huit hubs, préparation médiane de 3,97 h identique pour les trente vendeurs du profil `ci`, noms de produits en anglais (2 369 noms réels de grossiste en majuscules, 2 550 synthétiques), et toutes les descriptions sont le texte « Synthetic demo description for NOM. ». Le registre des promesses de livraison n'a donc rien à apprendre. L'équipe a décidé le 5 décembre : jeu **conforme à l'énoncé et varié**, délais différents, langue uniformisée en français.

### Décision

Le paquet **v3.1** est le paquet v3 passé dans une **surcouche déterministe** (`data/demo/overlay_v31.py`, bibliothèque standard seule). `generate.py` n'est pas modifié ni versionné (il exige l'extrait v2). Les comptes ne changent pas : mêmes lignes, mêmes 300 premières commandes du profil `ci`, mêmes identifiants `PRD_…`, `SELLER_SYN_…`, `OFFER_SYN_…`, `ORD_…`, `SHIP_SYN_…`, `HUB_SYN_…`. Seuls changent `carrier_id`, les horodatages dérivés des événements de livraison et les textes des produits.

**Circularité.** Les écarts de délai sont **injectés par nous** par cette surcouche. Le registre de promesses qui les retrouvera redécouvre une vérité que nous avons posée : il démontre que le mécanisme fonctionne, pas qu'il prédit le réel. Les données restent **synthétiques**, `provenance_kind` est inchangé, et le README le dit.

### Paramètres, fixés avant toute mesure

Aucun n'est ajusté après avoir regardé le résultat. Si un critère d'acceptation échoue, on corrige un bogue, pas un paramètre ; un changement de paramètre exige un nouvel amendement daté.

| Paramètre | Valeur |
|---|---|
| Graine | `20261206`. Tirage par empreinte : `SHA-256(graine \| rôle \| identifiant)`, sans état de générateur, donc indépendant de l'ordre des lignes |
| Transporteurs | 3. `CARRIER_SYN_01` « Standard » ×1,00, part 50 % ; `CARRIER_SYN_02` « Express » ×0,60, part 20 % ; `CARRIER_SYN_03` « Économique » ×1,50, part 30 %. Attribution par colis (empreinte). `CARRIER_SYN_01` garde son identifiant, son libellé devient français |
| Hubs lents | 2 sur 8, sur le **hub de destination** : `HUB_SYN_04` ×2,0 ; `HUB_SYN_06` ×1,4. `HUB_SYN_01` n'est jamais ralenti |
| Vendeurs lents | 8 sur 60 (les 8 plus petits `SHA-256(graine \| seller \| id)`), préparation CREATED → HANDED_TO_CARRIER ×3,0 |
| Cas particuliers | Express 20 %, Économique 30 %, vendeurs lents 8/60 (13 %), hubs lents 2/8. Aucun autre cas injecté |

**Mécanisme.** Pour un colis, soit H l'instant `HANDED_TO_CARRIER` d'origine.
1. Préparation : l'intervalle CREATED → H est multiplié par le facteur du vendeur ; le surplus décale tous les événements suivants.
2. Livraison : après H, chaque instant `t` devient `H' + (t − H) × f_transporteur × f_hub_destination`. La transformation est croissante, donc l'ordre des événements, `event_sequence` et le cycle de vie ne changent pas.
3. Plafond : un colis dont le dernier événement dépasserait l'instant du dernier événement du paquet d'origine voit son facteur réduit jusqu'à tenir dedans, pour que l'instantané final des hubs (occupation 0) reste vrai.
4. Colonnes dérivées recalculées : `handed_to_carrier_at`, `terminal_event_at`, `updated_at`. `estimated_delivery_at` devient la promesse nominale du transporteur : `H' + (estimé − H) × f_transporteur`, sans le facteur du hub ni celui du vendeur ; `is_late` est recalculé (`terminal > estimé`). Le retard d'un hub lent ou d'un vendeur lent apparaît donc comme un écart à la promesse, ce que le registre doit apprendre.
5. Tables liées à un événement, décalées du même écart que l'événement : avis (`reviewed_at`), mouvements `DISPATCH` et `RETURN_RECEIVED`, remboursements. Le script le vérifie contre `generate.py` avant d'écrire et refuse s'il trouve une autre dépendance.
6. Recalculés ensuite : `event_deliveries` (`received_at` = nouvel `event_at` + même bruit de transport d'origine, tri par arrivée), `hub_occupancy_history`, `hub_snapshot`, `SHA256SUMS`.

**Protection de la scène 2.** Le pic de `HUB_SYN_01` à 0,92 (279 sur 300) au point de contrôle 2026-05-31 12:00 ne doit pas bouger. Un colis ayant un événement sur `HUB_SYN_01` dans la fenêtre [point de contrôle − 14 j ; point de contrôle + 14 j] est **gelé** : ni facteur de transporteur, ni de hub, ni de vendeur. Les colis de cette fenêtre gardent alors leurs horodatages d'origine, mais leur `carrier_id` peut être réattribué (sans effet sur l'occupation).

**Critères d'acceptation, écrits avant la mesure.**
1. Comptes de toutes les tables, identifiants, clés étrangères et `provenance_kind` identiques à v3.
2. `verify.py` du paquet, non modifié, passe.
3. Occupation de `HUB_SYN_01` à l'instant du point de contrôle : identique à v3 (276 colis, ratio 0,92) ; lignes de `hub_occupancy_history` de `HUB_SYN_01` dans la fenêtre : identiques octet pour octet. Vérifié **avant** (sur v3) et **après**.
4. Les colis ne sont pas tous du même transporteur ; p50 Express ≤ 0,70 × p50 Standard et p50 Économique ≥ 1,30 × p50 Standard (délai H → dernier événement, colis livrés, hors gelés).
5. p50 du hub `HUB_SYN_04` ≥ 1,5 × la médiane des p50 des six autres hubs (hors `HUB_SYN_01`).
6. Préparation médiane des vendeurs lents ≥ 2,5 × celle des autres, hors gelés.
7. Aucun hub autre que `HUB_SYN_01` ne dépasse 0,60 d'occupation (pas de deuxième saturation).
8. Aucun événement après la date de l'instantané final ; occupation finale 0 partout.
9. Deux exécutions de la surcouche produisent des fichiers identiques octet pour octet (déterminisme), et la mesure avant/après est écrite dans un rapport versionné.

### Français

Les noms et descriptions des 4 919 produits passent en français par une **table de traduction versionnée** `data/demo/translations/products_fr.csv` (`product_id`, `name_fr`, `description_fr`, `provenance_kind`). La traduction est un **outil de préparation hors ligne** : elle n'est pas faite à l'exécution et le produit n'embarque aucune IA générative ; seule la table, relue, est appliquée.

- Les noms réels en majuscules de grossiste deviennent des noms français courants (casse normale). Les noms synthétiques sont traduits par dictionnaire.
- Les descriptions sont des **gabarits par catégorie** qui ne contiennent que ce que le nom et la catégorie disent : aucune matière, dimension, marque ni garantie inventée, aucune valeur d'attribut. Chaque description se termine par la mention « Description synthétique de démonstration », avec le vocabulaire imposé « synthétique » et « pseudonymisé ».
- Les textes s'alignent sur les libellés de catégories de `frontend/src/app/labels.ts`, sans y toucher.
- Relecture par échantillon par l'équipe (150 lignes, tirées par empreinte, réparties par catégorie) avant le paquet final.

**Contrainte découverte pendant la préparation.** Le `verify.py` du paquet classe les produits d'origine réelle par mots-clés **anglais** sur `name`, et ses schémas interdisent tout champ supplémentaire dans `products.jsonl`. Traduire `name` dans `products.jsonl` ferait donc échouer `verify.py`, qu'on ne modifie pas. Les textes français sont donc livrés dans une table ajoutée au paquet, `tables/product_translations_fr.csv` (clé `product_id`), et `products.jsonl` garde le nom anglais d'origine comme **nom source**. Le chargeur lit la table : `title` et `description` du catalogue viennent d'elle, le nom anglais reste dans un champ de provenance. C'est un changement de `data/demo/dataset.py` (non protégé) à faire avec le paquet.

Hors périmètre, à décider par l'équipe : `verify.py` exige que les clients s'appellent « Synthetic Customer … » et les adresses « Fictional … / Synthetic City ». Ces champs restent en anglais. Les noms des hubs (« Synthetic North Hub »), des vendeurs et des transporteurs peuvent être traduits sans effet sur `verify.py` ; on traduit transporteurs et hubs et on laisse les vendeurs en anglais.

### Sortie et publication

`Market_English_v3.1.zip`, construit hors dépôt, `verify.py` vert, nouvelle empreinte SHA-256. `data/demo/manifest.json` : url `dataset-v3.1` et sha256 ; comptes des profils inchangés. Le test de réception du jeu de données épingle l'URL et l'empreinte de la v3 : sa mise à jour est faite à part, par l'équipe. La publication de l'asset de release `dataset-v3.1` sur ce dépôt est aussi faite par l'équipe. Rien n'est importé dans les bases ni lancé dans Docker par cette étape.

### Résultat (2026-12-06)

Mesuré avec `overlay_v31.py`, paramètres inchangés depuis la validation de l'amendement ; détail dans `data/demo/overlay_v31_report.json`.

- Statut : **accepté** (validé par l'équipe le 2026-12-06). Le ZIP `Market_English_v3.1.zip` fait 44 429 715 octets, SHA-256 `2d49c280ead8d97d73b9fe81501f86b7c5b65d316513476a3712b01854d1a2a7` ; `verify.py` du paquet, non modifié, est vert (65 fichiers indexés).
- Critère 1 : comptes, identifiants et `provenance_kind` identiques, avec **une exception assumée** : la table `carriers` passe de 1 à 3 lignes, par construction (trois transporteurs).
- Critère 3 : occupation de `HUB_SYN_01` au point de contrôle : 276 colis sur 300 (ratio 0,92), avant et après ; 2 306 lignes de la fenêtre, empreinte identique avant et après. (Le texte initial disait 279 ; la valeur mesurée sur la v3 est 276.) Pic sur l'ensemble de la période : 0,93, inchangé.
- Critère 4 : p50 Standard 2,21 j, Express 1,32 j (×0,60), Économique 3,31 j (×1,50).
- Critère 5 : p50 de `HUB_SYN_04` 4,42 j contre 2,21 j pour les hubs non ralentis (×2,0) ; `HUB_SYN_06` 3,09 j.
- Critère 6 : les huit vendeurs lents sont retrouvés, dont cinq dans le profil `ci`.
- Critère 7 : pic d'occupation des autres hubs au plus 0,37 (`HUB_SYN_04`), donc sous 0,60.
- Critère 8 : aucun événement après le 2026-11-08 01:39 ; occupation finale 0 partout.
- Taux de retard (`is_late`) : 23,4 % contre 12,1 % dans la v3, effet attendu de promesses nominales par transporteur face à des retards injectés par hub et vendeur. 1 643 colis gelés pour la scène 2.
- Précision sur la mesure : les délais sont mesurés de `HANDED_TO_CARRIER` au dernier événement (p50 de la v3 : 2,17 j, p90 5,12 j), ce qui diffère de la mesure d'audit du 5 décembre (CREATED au dernier événement : 2,33 j et 5,29 j) ; les critères comparent les deux paquets avec la même définition.
- Français : 4 919 produits (2 369 noms réels traduits, 2 550 synthétiques composés). Hubs et transporteurs sont traduits ; vendeurs, clients et adresses restent en anglais (contrainte de `verify.py`). `dataset.py` lit la table et garde le nom source anglais hors base pour reconnaître les non-produits.
- Déterminisme : deux exécutions produisent le même ZIP (critère 9).
### Conséquences

- Un asset de plus à publier ; l'ancien paquet v3 reste valable pour qui l'a déjà.
- Les limites orales changent : « un seul hub saturé » reste vrai (les hubs lents restent sous 0,60) ; « délais variés » est une propriété **injectée**, à ne pas présenter comme observée ; le registre de promesses retrouve des écarts posés par la surcouche.
- Le taux de retard (`is_late`) change par construction (12 % dans la v3) ; il sera mesuré et indiqué dans le rapport.
