# Jeu de démonstration Market v3.1

`make fetch-data` télécharge l'asset épinglé dans `manifest.json`, contrôle son
SHA-256, puis exécute `python -B verify.py` du paquet. Un ZIP correct déjà
présent dans `.cache/` est réutilisé sans accès réseau. Un ZIP en cache dont
l'empreinte diffère (ancienne version) est supprimé puis retéléchargé et
revérifié ; un téléchargement qui ne correspond pas non plus au manifeste est
refusé (erreur fatale) avant toute extraction ou exécution.

Le ZIP reste en cache. Chaque utilisation extrait une copie temporaire neuve,
la vérifie et la supprime en quittant la commande. Les scripts du paquet
restent ceux de l'archive. Le paquet contient des séparateurs Windows dans
`SHA256SUMS` ; les noms de chemins de cette seule copie temporaire de l'index
sont adaptés à l'OS. Les empreintes, les données et `verify.py` sont conservés
à l'identique. Le vérificateur original contrôle tous les fichiers de son index (65 dans la v3.1) et la
couverture complète de son index. Le ZIP épinglé est conservé octet pour octet.

## Profils et correspondance

`make load-demo PROFILE=ci` charge le catalogue des 300 commandes dont les
identifiants sont les premiers dans l'ordre lexicographique. Il retient leurs
produits, toutes les offres de ces produits, les vendeurs de ces offres et
le premier vendeur de chaque produit. Ce profil contient 1 669 lignes de
commande, 887 produits, 1 341 offres et 30 vendeurs sur 11 catégories.
Le même sous-ensemble détermine les commandes et leurs lignes chargées dans PostgreSQL.

`make load-demo PROFILE=demo` charge les 4 919 produits, 7 406 offres et
60 vendeurs du paquet entier, ainsi que ses commandes, paiements, stocks et livraisons. `make up-demo` démarre la pile puis télécharge,
vérifie et charge ce profil complet. Un téléchargement indisponible est
signalé et la pile continue avec les fixtures locales. Une erreur d'intégrité,
de validation ou d'import termine la commande avec un code non nul.

Les identifiants `PRD_`, `SELLER_SYN_` et `OFFER_SYN_` restent ceux du paquet.
Les produits utilisent `name_fr` de `tables/product_translations_fr.csv` comme `title`
(repli sur `name` pour un paquet sans cette table) et `description_fr` comme `description`, `category_id` comme `category`,
le premier `seller_ids` comme `seller_id` et conservent leurs attributs.
Dans `electronics`, `synthetic_brand` fournit `attributes.brand`.
Les offres utilisent le prix de référence du produit en GBP, calculé avec
`Decimal` et arrondi au centime avec `ROUND_HALF_UP`. Les prix du paquet
possèdent déjà deux décimales. Les champs étrangers au modèle du catalogue
ne sont pas importés. Chaque document conserve son `provenance_kind` et
reçoit la date déterministe `2026-05-01T00:00:00Z` au type BSON date.

## Paquet v3.1 : délais variés et français

Le paquet v3.1 est le paquet v3 passé dans une surcouche déterministe, `data/demo/overlay_v31.py`
(bibliothèque standard seule ; décisions et paramètres dans l'ADR 0001, amendement du 2026-12-06). Les comptes, les
identifiants et les 300 premières commandes du profil `ci` ne changent pas ; `generate.py` n'est pas modifié.
Seule exception aux comptes : `carriers` passe de 1 à 3 lignes (transporteurs **synthétiques** de vitesses différentes).

- **Délais variés** : trois transporteurs (Express ×0,60, Standard ×1,00, Économique ×1,50), deux hubs de destination
  lents (`HUB_SYN_04` ×2,0, `HUB_SYN_06` ×1,4) et huit vendeurs lents (préparation ×3,0). Les écarts sont **injectés par
  nous** : un registre de promesses qui les retrouve redécouvre une vérité connue, pas un phénomène observé. Les données
  restent `synthetic`, `provenance_kind` est inchangé. La saturation de `HUB_SYN_01` (scène 2 : 0,92 le 2026-05-31 à
  12:00, 276 colis) est identique octet pour octet ; mesures avant et après dans `overlay_v31_report.json`.
- **Français** : `tables/product_translations_fr.csv` donne le nom et la description de chacun des 4 919 produits
  (2 369 noms réels du catalogue de référence traduits, 2 550 noms synthétiques composés). La table est versionnée dans
  `data/demo/translations/` (`real_names_fr.tsv`, relu par échantillon, et `build_products_fr.py`) ; la traduction est un
  outil de préparation hors ligne, le produit n'embarque aucune IA générative. Les descriptions ne contiennent
  aucune caractéristique inventée. `products.jsonl` garde le nom source anglais, qui sert à reconnaître les non-produits.
  Vendeurs et clients restent « synthétiques » ou « pseudonymisés » (jamais « anonymes »).

Reconstruction : `python -I data/demo/overlay_v31.py --source DOSSIER_V3 --out DOSSIER_V31 --translations data/demo/translations/products_fr.csv --report data/demo/overlay_v31_report.json --zip Market_English_v3.1.zip`.
Le ZIP publié est l'asset `dataset-v3.1` du dépôt public (publication par l'équipe).

## Photos des produits
Avec MinIO déjà démarré (profil Compose `data`), utiliser un paquet local depuis la racine du dépôt.

```bash
MARKET_IMAGES_PACKAGE=/chemin/vers/out_package make load-demo PROFILE=ci
```

Sous PowerShell, définir `$env:MARKET_IMAGES_PACKAGE = 'C:\chemin\vers\out_package'` avant `make load-demo PROFILE=ci`. Le profil `demo` charge les photos du catalogue complet.

Le chargeur se connecte à `http://127.0.0.1:9000` par défaut. `MARKET_IMAGES_MINIO_URL` permet d'indiquer une autre adresse HTTP sur la boucle locale. Il lit `MINIO_ROOT_USER` (par défaut `minio-local`) et `MINIO_ROOT_PASSWORD` (obligatoire si MinIO répond) dans l'environnement. Les valeurs absentes sont cherchées dans `.env`. Les valeurs des identifiants restent confidentielles.

L'asset de la release `images-v1` est un ZIP avec `manifest.jsonl`, `products_images.jsonl` et `images/` à la racine. Le téléchargement est activé quand `images.url` et `images.sha256` sont renseignés dans `manifest.json`. Le chargeur extrait une archive vérifiée (128 Mio décompressés au maximum) dans `.cache/images/` et revérifie les WebP à chaque chargement. Les fichiers de repli livrés avec le paquet sont ignorés. `credits.json` est construit à partir du manifeste des WebP et publié avec les photos.

Sans paquet disponible, le chargement du jeu continue. Si MinIO refuse la connexion, les clés du paquet vérifié sont tout de même écrites dans MongoDB. Une erreur d'intégrité, d'authentification ou un envoi interrompu fait échouer la commande. Le récapitulatif compte les objets envoyés, inchangés et ignorés, crédits compris. Un nouvel import reprend les objets déjà chargés si leur empreinte correspond.

## Schémas et import

Les 26 schémas convertis sont versionnés dans `services/catalog/schemas/`.
Ils gardent les contraintes des attributs du paquet, avec les types BSON
adaptés. `books` et `electronics` forment une union avec les fixtures.
Les attributs du paquet y sont optionnels, `electronics` exige toujours
`brand` et `warranty_months`, et un ISBN fourni dans `books` garde son motif.
Les attributs d'une autre catégorie restent refusés.

Pour régénérer les schémas depuis le paquet vérifié, lancer
`python3 -m data.demo schemas`, puis relire les changements versionnés.

Avant chaque import, le chargeur reconstruit et démarre le catalogue avec
`docker compose up -d --build --wait catalog`. Son démarrage applique les
validateurs depuis l'image reconstruite. Le chargeur copie ces validateurs
dans trois collections temporaires et les impose à `mongoimport`.
Un rejet fait échouer la commande avec le nom de la collection et le nombre
de rejets, avant publication dans les collections actives.

Après validation de toutes les préparations, les documents sont publiés
par lots avec upsert, parents avant enfants. Les anciens documents du jeu
absents du profil sont retirés, enfants avant parents, en filtrant strictement
leurs préfixes. Ainsi, passer de `demo` à `ci` retrouve les comptes du manifeste
et préserve les fixtures et les autres documents. Une interruption pendant
la publication peut laisser une union partielle des profils ; relancer la
même commande réconcilie cet état. La publication multicollection n'est pas
une transaction. Les collections temporaires sont supprimées en fin de commande.
Deux imports simultanés depuis le même checkout sont refusés par un verrou
de fichier libéré automatiquement à la fermeture du processus. Des imports
depuis plusieurs checkouts vers la même base doivent être coordonnés.

## Commandes, paiements et stock (S2)

Après le catalogue, la même commande charge les tables PostgreSQL.
`make up-demo` utilise aussi ce chemin. Lancer d'abord `make up` pour appliquer
les migrations des services `order`, `payment`, `inventory` et `delivery`. Une table
absente fait échouer l'import avec l'indication de lancer `make up`.

| Lignes chargées | `ci` | `demo` |
|---|---:|---:|
| Commandes | 300 | 16 136 |
| Lignes de commande | 1 669 | 50 919 |
| Paiements | 344 | 17 463 |
| Positions de stock | 1 341 | 7 406 |
| Réservations | 160 | 901 |
| Mouvements | 22 590 | 59 834 |

Le lecteur réutilise `read_catalog`, ses commandes et ses offres retenues.
Les lignes et paiements suivent les commandes ; stock, réservations et
mouvements suivent les offres. La correspondance `sku = offer_id` utilise
le couple produit/vendeur pour les lignes, le triplet produit/vendeur/hub
pour le stock. Une référence absente du paquet est une erreur explicite,
même si elle se trouve hors de la sélection `ci`. Un mouvement d'une offre
retenue peut référencer une ligne d'une commande non retenue : son
`order_item_id` est alors chargé à `NULL` en `ci`. Les réservations du paquet
ont toujours `order_id` nul.

Les commandes portent `status=CONFIRMED`, le statut du paquet dans
`historical_status` et `merchandise_total_gbp` dans `total_gbp`. Les quantités
et `unit_price_gbp` des lignes sont conservés séparément, sans conversion
par flottant. Paiements : captures et remboursements, statut `SUCCEEDED`,
`payment_at` vers `created_at`. Stock : `available_quantity`,
`reserved_quantity` et `on_hand_quantity` vers `available`, `reserved` et
`on_hand`, `snapshot_at` vers `updated_at`. Tous les horodatages sans fuseau
sont interprétés comme UTC (**hypothèse de l'ADR 0001**) et écrits avec un
fuseau explicite ; la session psql utilise aussi UTC. La devise reste GBP.
Les identifiants clients sont pseudonymisés à la source et restent des
données personnelles indirectes.

Le script `.cache/postgres.sql` est écrit en octets UTF-8, fins de ligne LF,
et passé tel quel à une seule session `psql -v ON_ERROR_STOP=1`. Les
`\copy … FROM STDIN` incluent les données dans le script. Une transaction
contrôle la présence des tables et recharge uniquement les lignes du jeu.
Le stock, les commandes et les expéditions passent par des tables temporaires.
L'import les met à jour sur leur clé et retire seulement les parents absents
du paquet dont aucune ligne ne dépend. Les réservations API en cours
ou confirmées sont prises en compte dans le stock du paquet. Les contraintes
restent actives et une erreur SQL annule la transaction.
Les comptes du profil portent sur les lignes du paquet courant présentes en
base. Un ancien parent encore référencé conserve sa provenance sans compter
dans ce profil. Les comptes sont comparés au manifeste, comme ceux du
catalogue. Aucun import n'écrit dans `saga_instances`,
`outbox` ou `idempotency_keys`, et aucun événement n'est publié.

La publication MongoDB et la transaction PostgreSQL sont successives,
sans transaction distribuée : si PostgreSQL échoue après publication du
catalogue, la commande échoue et doit être relancée. Le script du cache
contient les données pseudonymisées du profil ; il n'est jamais versionné.

## Livraison (S3)

| Lignes chargées | `ci` | `demo` |
|---|---:|---:|
| Hubs | 8 | 8 |
| Colis | 1 306 | 44 986 |
| Articles de colis | 1 669 | 50 919 |
| Événements de livraison | 10 865 | 374 222 |

En `ci`, les colis, leurs articles et leurs événements suivent les 300 commandes
retenues. Les deux profils chargent les huit hubs `HUB_SYN_…` de `hubs.csv`.
Ils sont `LOCAL` et exclus de l'affectation automatique (`assignable = false`).
Le nom vient de `name`, avec l'identifiant comme repli. La capacité du paquet
est de 300 places. L'occupation est la somme du relevé final de `hub_snapshot.csv`
(0 partout) et des places prises manuellement. Le chargeur met à jour ces hubs
et leur occupation sur place. `make seed` fournit les hubs de départ, dont
`HUB-TEST-10`. Le seuil de saturation reste une hypothèse configurée via
`HUB_SATURATION_THRESHOLD` en S4.

`shipments.csv` fournit l'identifiant du colis, le hub de destination
(`hub_id`, où se produisent tous les `AT_HUB` du paquet), le hub d'origine,
le transporteur, le numéro de suivi et le statut. Le client pseudonymisé
vient de la commande dans `orders.csv`. `shipment_items.csv` conserve
l'identifiant de ligne et la quantité.

- Par hypothèse, `created_at` vient de l'`event_at` de l'événement `CREATED` de rang 1.
- Par hypothèse, `updated_at` vient de `terminal_event_at`.
- Par hypothèse, `shipment_items.sku` reprend l'`offer_id` retrouvé par produit et vendeur
  pour la ligne de commande. Une correspondance introuvable donne `NULL`.
- Par hypothèse, les horodatages sans fuseau sont interprétés comme UTC.

`delivery_events.csv` fournit le statut (`event_type`), la date (`event_at`),
le hub, le mouvement d'occupation et l'identifiant source. L'UUID importé est
`uuid5(NAMESPACE_URL, "market:shipment-event:" + source_event_id)`.
Chaque UUID est enregistré comme `APPLIED` dans `processed_events`, avec
les champs de réponse API à `NULL`. Lors d'un rechargement, la transaction
remplace uniquement les marqueurs des événements du jeu déjà chargés ou
entrants, y compris ceux que le rejeu aurait marqués `UNKNOWN_SHIPMENT`.
`provenance_kind` est conservé sur les hubs, colis, articles et événements.

Les 1 327 événements `RETURN_PROCESSED` restent dans le paquet pour la zone raw
en S5, avec `address_id`, `handed_to_carrier_at`, `estimated_delivery_at`,
`terminal_event_at` (hors `updated_at`) et les indicateurs `is_late` et `saturation_hold`. S3
conserve `carrier_id` dans les colis et laisse `carriers.csv` dans le paquet.

### Rejeu du flux bruité

Après `make load-demo PROFILE=demo`, lancer `python3 -m data.demo replay` depuis
la racine du dépôt. Le fichier
`event_deliveries.csv` reste dans le paquet. La commande extrait et vérifie
une copie temporaire, monte son dossier `tables/` en lecture seule dans
le simulateur, puis publie sur Kafka. Sous Linux, la commande rend le dossier
monté et le CSV lisibles par l'UID 10001 du simulateur. Ces permissions
s'appliquent à l'extraction temporaire, qui est supprimée à la fin.

La vitesse par défaut (`--speed 20000`) divise l'écart entre les horodatages
`received_at` par 20 000. Les 193 jours du flux donnent environ 14 minutes
de rythme simulé. Sur Docker Desktop, la phase de publication s'est terminée
après 14 min 31 s, extraction et vérification du paquet comprises, avec
381 828 messages publiés. Le groupe `delivery` a fini de les consommer environ
33 min 15 s après le début de la simulation. Les options `--duplicate-rate`, `--max-delay-seconds`,
`--shuffle` et `--seed` sont transmises au simulateur.

Pour constater la fin, attendre que la colonne `LAG` du groupe `delivery`
affiche zéro sur toutes les partitions de `shipments.events`, puis comparer
les comptes par issue aux valeurs relevées avant le rejeu.

```sh
docker compose exec -T kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server kafka:9092 --describe --group delivery
docker compose exec -T postgres psql -U postgres -d market -c "SELECT outcome, count(*) FROM delivery.processed_events GROUP BY outcome ORDER BY outcome;"
```

Lors de la mesure sur le profil `demo`, la requête a donné 374 222 `APPLIED`
avant et après le rejeu, et aucune ligne `REJECTED` ou `UNKNOWN_SHIPMENT`.

Le chargement complet prépare les UUID que le consommateur dédoublonne.
Avec le profil `ci`, la plupart des colis du flux complet sont inconnus et
leurs événements sont enregistrés avec l'issue `UNKNOWN_SHIPMENT`.

### Commandes variées dans le flux

Depuis la racine du dépôt, sur la pile locale avec les comptes de démonstration
et du stock disponible, lancer `make demo-orders` pour tenter 40 commandes,
ou `make demo-orders COUNT=60` pour modifier ce nombre.

```sh
export ENVIRONMENT=local
python -m data.demo orders --count 40 --interval 0.5 --seed 42 --low-share 0.3
```

La commande exige `ENVIRONMENT=local`, exporté automatiquement par la cible Make.
`MARKET_GATEWAY_URL` doit utiliser HTTP sur `localhost`, `127.0.0.1` ou `[::1]`
(par défaut `http://127.0.0.1:8080`). La commande alterne les deux comptes clients
de démonstration. Pour `DEMO_CUSTOMER_PASSWORD` et `DEMO_CLIENT_PASSWORD`, elle
consulte l’environnement, puis le fichier `.env` à la racine, puis le défaut du
service Auth dans Compose. Une valeur explicitement vide provoque une erreur.

Chaque panier contient de un à quatre produits distincts à raison de une à trois
unités par produit. Le tirage utilise les statuts du catalogue public au démarrage.
`--low-share` vise une part de 0,3 (hypothèse) de références `low` par défaut, selon
les références qui peuvent entrer dans chaque panier. Les valeurs 0 et 1
sélectionnent exclusivement les références `available` et `low`, respectivement.
Les références `out_of_stock` sont exclues. Sur un même
catalogue, `--seed` reproduit les paniers et chaque tentative garde une clé
d’idempotence unique. La pause de 0,5 seconde par défaut laisse les commandes
arriver progressivement dans le flux. Le résumé affiche uniquement les
comptes de commandes acceptées, de refus par code HTTP et d’erreurs réseau.
Le code de sortie est 0 si chaque tentative de commande reçoit une réponse HTTP,
y compris les refus métier (409 ou 422). Un échec de préparation ou une requête
sans réponse HTTP donne le code 1.

## Tests et provenance

`uv run --frozen pytest data/demo/tests -m "not live"` teste le téléchargement authentifié,
la sélection fermée, la correspondance, les schémas et les erreurs d'import.
Après `make up`, le test marqué `live` vérifie également le rejet réel d'un
ISBN invalide par MongoDB et la conservation des collections actives.
Le chargeur s'exécute avec la bibliothèque standard Python seule.

La source historique est UCI Online Retail II, Chen 2012, sous licence
CC BY 4.0. Les noms, quantités, prix et regroupements de factures observés
proviennent d'un grossiste britannique d'articles cadeaux. Les vendeurs,
offres, 15 catégories et les données de fonctionnement de la marketplace
sont synthétiques. Les identifiants clients sont pseudonymisés. La version 3
est reconstruite depuis l'extrait brut du paquet v2. Le paquet conserve ses
fichiers de licence, ses rapports et sa provenance dans l'archive.

Source UCI : https://doi.org/10.24432/C5CG6D
