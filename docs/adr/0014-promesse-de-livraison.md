# 0014. Enregistrer la promesse de livraison et la réviser sur saturation

- Statut : accepté
- Date : 2026-12-06

## Contexte

Une marketplace affiche en général une date de livraison unique et optimiste, puis la corrige sans le dire. phileas veut une promesse traçable : ce qui a été promis, quand, sur quelle base, et ce qui l'a fait changer.

Les données de livraison sont entièrement synthétiques (voir l'[ADR 0001](0001-jeu-de-donnees-de-demonstration.md)). Entre la création de l'expédition et la livraison (CREATED → DELIVERED), on mesure sur le profil `ci` du jeu v3.1 retenu pour la soutenance (mesure du 7 décembre 2026) un p50 de 72,57 h et un p90 de 147,97 h sur les 1 262 colis livrés, arrondis à 73 h et 148 h. Les 44 colis retournés sont exclus. Sur le jeu v3 (mesure transmise le 5 décembre, non refaite par nous), les huit hubs avaient la même médiane et il n'y avait qu'un transporteur : une fenêtre unique s'imposait. **Le jeu v3.1 est moins plat** : trois transporteurs, et une médiane par hub de 57 h à 78 h, sauf HUB_SYN_04 à 110 h. Une fenêtre unique est donc ici un choix de périmètre minimal (décision du 5 décembre), non une conséquence des données : elle sur-estime les colis de la plupart des hubs et sous-estime ceux de HUB_SYN_04.

Le service `delivery` crée déjà les expéditions dans une transaction unique (voir l'[ADR 0002](0002-occupation-des-hubs.md)). Il reçoit aussi les alertes de saturation calculées par Spark (voir l'[ADR 0003](0003-saturation-des-hubs.md)). Spark émet une alerte par franchissement à la hausse, avec un identifiant stable, et `delivery` ne rouvre un hub que par le seed.

## Options étudiées

| Option | Avantages | Inconvénients |
|---|---|---|
| Colonne `promised_to` mise à jour sur `shipments` | une colonne, aucune table | l'historique est perdu ; on ne peut plus dire ce qui avait été promis avant la saturation |
| Table de promesses versionnée, en ajout seul | historique complet, cause de chaque révision, idempotence héritée des alertes | une table et une migration de plus |
| Fenêtre par hub, transporteur ou vendeur | promesse plus fine | données plates : la différence serait inventée |
| Retard chiffré sur saturation | date révisée concrète | aucun coefficient mesuré |
| Événement Kafka `DeliveryPromised` | promesse visible par d'autres services | contrat de plus, sans consommateur dans cette étape |

## Décision

- La table `delivery.promises` est versionnée, de clé `(shipment_id, version)`. Des contrôles imposent la cohérence d'une ligne : `version >= 1`, `basis_n > 0`, `promised_to >= promised_from`, `reason` vaut `INITIAL` ou `HUB_SATURATED`, la version 1 et elle seule est `INITIAL`, et seule une révision porte un `source_event_id`. Un déclencheur refuse toute mise à jour, y compris au rôle `delivery_svc` qui possède le schéma. Il ne bloque ni `DELETE` ni `TRUNCATE` : les lignes disparaissent par la cascade de suppression d'une expédition (nettoyage des tests), jamais par l'application. « Ajout seul » est donc une règle de l'application, garantie contre la mise à jour, pas contre un administrateur.
- La version 1 (`INITIAL`) est écrite dans la transaction de création de l'expédition, avec une fenêtre globale [`created_at` + p50, `created_at` + p90]. Le p50, le p90, la taille de la base (`basis_n`) et son libellé sont lus de la configuration (`PROMISE_*`). Ce sont des hypothèses tirées d'une mesure sur colis synthétiques. Le rejeu d'une création n'écrit rien.
- Une alerte `HubSaturationAlert.v1` enregistrée dans `processed_alerts` révise les expéditions ouvertes du hub. Chacune reçoit une version suivante `HUB_SATURATED`, avec la même fenêtre et `source_event_id` = l'alerte. Une expédition dont la dernière version est déjà `HUB_SATURATED` ne reçoit rien de plus.
- La révision se fait dans une seconde transaction, juste après le passage du hub à `SATURATED`, qui reste inchangé. La saturation n'attend donc jamais les expéditions, même pendant un afflux d'événements sur le hub.
- La révision dépend de l'enregistrement de l'alerte, et non du changement d'état du hub. Le hub peut en effet être déjà `SATURATED` côté `delivery` lors d'un second franchissement.
- Le client lit toutes les versions de sa propre expédition dans le détail `GET /v1/shipments/{shipment_id}`, avec le libellé de la base (« colis synthétiques »). L'interface affiche deux seuils (« la moitié des colis comparables arrive avant le …, neuf sur dix avant le … ») et non une fourchette : l'intervalle [p50, p90] ne contient que 40 % des colis livrés.

## Conséquences

- Une alerte rejouée ne crée pas de seconde révision : l'idempotence vient de `processed_alerts` et de `UNIQUE (shipment_id, source_event_id)`.
- La révision n'avance pas la date. Elle retire la garantie (« hub en tension : date non garantie »), faute de mesure permettant de chiffrer un retard.
- La fenêtre ne dépend ni du hub, ni du transporteur, ni du vendeur. Sur le jeu v3.1, c'est une limite connue (voir Contexte) : la promesse d'un colis de HUB_SYN_04 est trop optimiste. Les fenêtres par hub, transporteur ou vendeur sont coupées de cette étape. Elle est à refaire si le jeu de démonstration change encore.
- Les expéditions importées du jeu de démonstration n'ont pas de promesse, et aucun calcul rétroactif n'est fait.
- Un hub rouvert par le seed ne restaure pas la garantie : aucune version « retour à la normale » n'existe dans cette étape.
- Limite : si la seconde transaction échoue et que l'alerte n'est rejouée qu'après une réouverture du hub par le seed, elle révise aussi les expéditions rattachées depuis. Le cas suppose un échec non rejoué avant le seed ; il n'est pas traité.
- Limites de preuve : la branche `ON CONFLICT DO NOTHING` (deux révisions concurrentes, ou même alerte hors garde) et l'effet réel du `lock_timeout` de 2 s (erreur `55P03` remontée au consommateur) ne sont pas exercés par un test live ; le comportement attendu est justifié par lecture, et l'échec de la seconde transaction est testé avec une erreur simulée.
- Limite de l'« ajout seul » : le déclencheur refuse les `UPDATE` ; un `DELETE` ou un `TRUNCATE` n'est pas bloqué, et `delivery_svc`, propriétaire de la table, pourrait retirer le déclencheur. La suppression d'une expédition efface ses promesses (`ON DELETE CASCADE`, choix du 6 décembre, nécessaire aux tests existants). Une vraie garantie demanderait un rôle de migration distinct du rôle applicatif : dette assumée, hors périmètre de S9. Les seuils `PROMISE_*` n'ont pas de borne haute (configuration d'opérateur).
- La promesse ne dit pas si elle a été tenue. Le taux de promesses tenues est coupé.
- Si la seconde transaction échoue, l'alerte n'est pas acquittée et Kafka la rejoue. Le passage à `SATURATED` est alors sans effet, et la révision recommence. `UNIQUE (shipment_id, source_event_id)` empêche un doublon. Entre les deux transactions, une expédition peut être affichée brièvement sans sa révision.
- La révision lit les expéditions après la validation du passage à `SATURATED`. Une création concurrente sur ce hub a été attendue par ce passage (verrou de la ligne `hub_occupancy`), donc elle est vue. La révision ne verrouille aucun hub : elle ne peut pas former d'interblocage avec `apply_event`, qui verrouille une expédition puis son hub. Deux tests live avec verrou tenu le vérifient.

## Alternative écartée à citer à l'oral

« Nous enregistrons la promesse au lieu de la recalculer, pour pouvoir dire ce qui avait été promis avant la saturation. » Mettre à jour une colonne de date aurait été plus simple, mais aurait effacé exactement ce que l'on veut montrer.
