# Service delivery

API de livraison : une expédition par vendeur et commande, affectation de places
dans un hub, historique partitionné et consommation de `shipments.events`.
Le schéma PostgreSQL est `delivery`, le rôle est `delivery_svc`.

## Configuration du service

| Variable | Défaut |
|---|---|
| `ENVIRONMENT` | `local` |
| `POSTGRES_HOST` | `postgres` |
| `POSTGRES_PORT` | `5432` |
| `POSTGRES_DB` | `market` |
| `DELIVERY_DB_PASSWORD` | exigé, aucun défaut |
| `KAFKA_BOOTSTRAP_SERVERS` | `kafka:9092,kafka-2:9092,kafka-3:9092` |
| `LOG_LEVEL` | `INFO` |
| `SHIPMENT_DELAY_MINUTES` | `120` |
| `PROMISE_P50_HOURS` | `73` (hypothèse) |
| `PROMISE_P90_HOURS` | `148` (hypothèse, refusé s'il est inférieur au p50) |
| `PROMISE_BASIS_N` | `1262` |
| `PROMISE_BASIS_LABEL` | `1 262 colis livrés synthétiques du jeu de démonstration` (doit contenir « synthétique ») |

`python -m market_delivery.openapi` exporte le contrat sans connexion externe.
L'export impose LF et accepte un chemin de destination pour les tests, qui
n'écrivent jamais dans le contrat versionné. `/healthz` est la vivacité ;
`/readyz` vérifie PostgreSQL et n'a pas de dépendance dure à Kafka.

L'image copie les métadonnées de tous les membres de l'espace de travail,
simulateur compris. Elle installe les dépendances figées sans le groupe dev,
embarque les migrations, puis tourne sous UID 10001. Au démarrage :
`alembic -c /app/services/delivery/alembic.ini upgrade head`, puis
`uvicorn market_delivery.main:app --host 0.0.0.0 --port 8000 --workers 1`.
Les scripts de migration utilisent une instruction par appel Alembic.

## Lectures et droits

- `GET /v1/hubs` renvoie `{items}` avec les capacités, les places tenues (`held`)
  et le statut persisté. Le détail du hub expose toujours le compteur `occupied`.
- `GET /v1/shipments/delays` renvoie `{items, threshold_minutes}`. Le seuil peut être
  fourni en paramètre. L'âge en minutes entières est calculé depuis le dernier
  événement, ou depuis la création en l'absence d'événement. Les expéditions
  livrées et retournées sont exclues.
  La liste est plafonnée aux 100 retards les plus anciens : le compteur du tableau de
  bord plafonne donc aussi à 100 (limite assumée, sans indicateur de troncature).
- `GET /v1/shipments/by-orders?order_ids=a,b` renvoie un état par commande ayant
  des expéditions, pour 50 identifiants au plus. Un échec prime sur les autres
  états, puis viennent la livraison complète et la présence d'un trajet en cours.

Ces lectures et le détail d'un hub sont réservés à `INTERNAL_READERS`.
Les clients peuvent lire leurs propres expéditions. Les affectations et
l'application d'événements via HTTP exigent `LOGISTICS_WRITERS`.

## Promesse de livraison

Le registre `delivery.promises` est en ajout seul (migration `delivery_0004`) : un
déclencheur refuse tout `UPDATE`, y compris pour `delivery_svc`. La version 1 est
écrite dans la transaction de création de l'expédition : `promised_from` et
`promised_to` valent `created_at` plus `PROMISE_P50_HOURS` et `PROMISE_P90_HOURS`.
Un rejeu de création n'écrit rien. Quand Spark déclare un hub saturé, une seconde
transaction ajoute une version `HUB_SATURATED` à chaque expédition ouverte du hub
(même fenêtre, même base, aucun retard chiffré), une seule fois par alerte
(`UNIQUE (shipment_id, source_event_id)`). Si cette seconde transaction échoue,
l'alerte n'est pas acquittée et Kafka la rejoue ; la saturation du hub, elle, est
déjà validée. Le détail `GET /v1/shipments/{id}` renvoie `promises` (toutes les
versions) et `basis_label` ; une expédition importée a `promises: []`.
Les valeurs sont des **hypothèses** mesurées sur des colis synthétiques, pas un
engagement tenu. Voir l'[ADR 0014](../../docs/adr/0014-promesse-de-livraison.pdf).

## État, occupation et reprise

La machine à états suit `CREATED → PICKING → PACKED → HANDED_TO_CARRIER →
IN_TRANSIT → AT_HUB → OUT_FOR_DELIVERY → DELIVERED`. Une tentative échouée suit
`OUT_FOR_DELIVERY → FAILED_ATTEMPT → AT_HUB` ; un retour termine à `RETURNED`
depuis `OUT_FOR_DELIVERY`. Aucune sortie d'un état terminal n'est acceptée.

Voir [l'ADR des places tenues](../../docs/adr/0002-occupation-des-hubs.pdf) :
une expédition tient une place de l'affectation à l'état terminal ; ce n'est
pas la présence physique du transporteur. `occupancy_delta` est conservé dans
l'historique, sans modifier ce compteur. Le premier hub local ouvert et affectable, par
identifiant croissant, est choisi avec un `UPDATE` conditionnel unique. Un hub
verrouillé est attendu. Sans hub local ouvert disposant d'une place, l'expédition reste sans hub.
`HUB-TEST-10` est réservé à l'affectation explicite, jamais automatique.

Création, lignes, historique initial et occupation sont dans une transaction.
Un verrou transactionnel par commande sérialise les créations concurrentes ;
`UNIQUE (order_id, seller_id)` complète cette protection. L'empreinte des lignes
triées et du client permet de rejouer les mêmes lignes indépendamment de leur
ordre, et de refuser un corps différent avec 409. Cette colonne est nullable
pour les imports historiques, qui ne sont pas des créations API.

Événements : verrou transactionnel par `event_id`, puis verrou de l'expédition.
Transition, historique, occupation, `processed_events` et première réponse sont
commités ensemble. Un événement refusé ou visant une expédition inconnue reste
définitivement refusé au rejeu ; le désordre peut donc bloquer une expédition.
L'historique se trie par `occurred_at`, puis par un numéro d'application généré
par la base, y compris entre partitions. La clé UUID globale du dédoublonnage
est séparée de la clé composite de l'historique partitionné. Les réponses des
imports historiques sont relues depuis leur événement, sans utiliser le statut
d'un message de rejeu éventuellement différent.

## Kafka

Groupe `delivery`, `auto.offset.reset=earliest`, `enable.auto.commit=false`,
`enable.auto.offset.store=false`. Un groupe neuf lit aussi les événements
publiés avant son assignation ; `latest` les perdrait. Le topic
`shipments.events` est créé à la volée par le broker, sans commande séparée.

Le consommateur valide le contrat `ShipmentStatusChanged.v1` : UUID, version 1,
UTC, dix statuts et delta physique dans −1/0/1. Les chaînes contenant un caractère
nul (`\u0000`) sont refusées avant accès SQL, dans le message et dans les entrées API
(422). Un message illisible ou hors
contrat est journalisé et compté, puis acquitté sans écriture en base. Un
événement métier refusé est enregistré et acquitté après la transaction.
Les compteurs `unreadable_messages`, `rejected_events`, `application_errors` et
`transient_errors` sont
portés par le consommateur et apparaissent dans les journaux JSON du dépôt.

La construction, l'abonnement, le poll, l'ack et la fermeture du client Kafka
synchrone passent hors de la boucle asyncio. L'ack est synchrone et suit le
commit PostgreSQL. Une erreur de données SQL (`DataError` ou SQLSTATE de classe 22)
ou une occupation incohérente à la libération annule la transaction ; le message
est alors journalisé en erreur avec son `event_id`, compté dans `application_errors`,
puis acquitté dès ce premier échec déterministe pour ne pas bloquer la partition.
Ce rejet n'écrit ni historique ni `processed_events` : les journaux permettent une
intervention manuelle ; aucune file de rejet ni réparation automatique n'est ajoutée.
Une erreur transitoire (base injoignable, deadlock), une exception non classée ou
une erreur d'acquittement ferme le consommateur et le recrée depuis le dernier
décalage commité, sans acquitter le message en échec. Les doublons déjà commités
sont absorbés par la base.
Livraison au moins une fois, sans promesse « exactly-once ». Le service démarre
sans Kafka et réessaie ; une série d'échecs produit une trace à la première
occurrence, puis des avertissements sans trace jusqu'au traitement réussi d'un
message. Arrêt après le poll courant puis fermeture du client.

Le groupe `delivery-alerts` lit `hubs.alerts` depuis `earliest`. Il attend
silencieusement si Spark doit encore créer le topic et rafraîchit les
métadonnées toutes les cinq secondes. Une alerte `HubSaturationAlert.v1` est
enregistrée par `event_id` dans `delivery.processed_alerts` et fait passer le hub
à `SATURATED` dans la même transaction, avant l'acquittement. Un message hors
contrat est compté, journalisé, puis acquitté sans écriture en base.

Le statut `SATURATED` reflète la présence physique mesurée en temps réel.
L'affectation exige à la fois un statut `OPEN` et une place disponible dans le
compteur des places tenues. Le seed rétablit `OPEN` et conserve les identifiants
des alertes déjà traitées pour que leur rejeu ne réapplique pas la saturation.

## API et confiance réseau

- `POST /v1/shipments` est une route entre services sans authentification,
  à conserver sur le réseau Docker : jamais exposée par la passerelle.
  Le corps contient `order_id`, `customer_id` et `lines` avec vendeur, SKU et
  quantité entière positive ; réponse 201, même commande et mêmes expéditions
  au rejeu, 409 si les lignes ou le client diffèrent.
- `GET /v1/orders/{id}/shipments` et `GET /v1/shipments/{id}` : identité
  `X-User-Id` et `X-User-Role` obligatoire, sinon 401 ; client propriétaire
  seulement (404 pour l'autre client), `ops` lit tout.
- `POST /v1/shipments/{id}/events` : `ops` seulement, UUID, statut et date UTC
  optionnelle ; même chemin transactionnel que Kafka, même réponse au rejeu.
- `GET /v1/hubs/{id}` et `POST /v1/hubs/{id}/assign` : `ops` seulement.
  La lecture indique si le hub est `OPEN` ou `SATURATED`.
  Affecter sans corps crée une place manuelle ; un corps `shipment_id` rattache
  une expédition non terminale sans hub. Hub plein, hub saturé ou expédition incompatible :
  409 ; identifiant inconnu : 404. Le contrôle du rôle précède toute écriture.
- `POST /v1/hubs/assign` : `ops` seulement, corps `{"preferred_hub": "HUB-TEST-10"}`.
  Une instruction SQL réserve une place manuelle dans le hub préféré s'il est ouvert
  et disponible, ou dans le premier voisin ouvert et disponible par identifiant croissant.
  La réponse 200 donne le hub retenu, son occupation et sa capacité. Hub préféré
  inconnu : 404. Aucune place disponible : 409.

Le réseau Docker est la frontière de confiance : les en-têtes d'identité
arrivent de la passerelle, ils ne sont pas vérifiés cryptographiquement ici.
L'affectation, les réaffectations et le seed doivent être coordonnés avec les
opérations de maintenance ; aucun appel HTTP sortant ne tient une transaction.

## Données de départ et plans

`python -m market_delivery.seed` refuse hors `ENVIRONMENT=local`, avant même
l'ouverture d'une connexion. Il crée deux hubs régionaux de capacité 1000,
quatre locaux de capacité 300, et `HUB-TEST-10` de capacité 10, avec leurs liens
locaux/régionaux et voisins. Il enlève les places manuelles du hub de test,
détache ses expéditions, reconstruit l'occupation des hubs de départ depuis les
expéditions non terminales et les places manuelles, et rétablit `OPEN`.
Le hub de test est lié à `HUB-LOC-1` et `HUB-REG-1`.
Ce nettoyage local est idempotent ; les hubs du jeu de démonstration ne sont
pas modifiés.

[Plans mesurés avant et après index](../../docs/database/explain-delivery.md),
procédure reproductible dans `explain/plans.sql`. Les index ajoutent un coût
aux écritures de statut et d'historique, en contrepartie d'une reconstruction
et d'une lecture d'historique sélectives.

Pour les essais sans modification du compose, construire
`docker build -f services/delivery/Dockerfile -t market-delivery:dev .`, puis
lancer l'image sur le réseau de la pile jetable avec les variables ci-dessus.
Les tests du service utilisent des doubles transactionnels ; ils ne prouvent
pas la course SQL sur la dernière place. Celle-ci est vérifiée sur PostgreSQL
réel lors des essais de l'image et par les essais sur la pile complète.
