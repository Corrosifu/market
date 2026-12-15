# 0002. Places tenues dans les hubs

- Statut : accepté ; l'hypothèse de modèle reste à valider avec l'encadrant.
- Date : 2026-11-24

## Contexte

Le service de livraison doit décider si un hub peut prendre en charge une
expédition et garantir la disponibilité de sa place entre deux tentatives.
Le suivi de la saturation répond à une autre question : combien de colis sont
physiquement présents selon les événements du transporteur ? Les deux mesures
évoluent à des moments différents du parcours.

## Décision

`delivery.hub_occupancy.occupied` mesure la capacité réservée : une expédition
prend une place lors de son affectation et la rend une seule fois à `DELIVERED`
ou `RETURNED`. Ses passages par `AT_HUB`, `OUT_FOR_DELIVERY` ou une nouvelle
tentative ne changent pas cette réservation. Un appel manuel sans expédition
crée une ligne `hub_manual_places` ; cette place demeure jusqu'au nettoyage
local du seed de `HUB-TEST-10`. Une expédition terminale conserve son `hub_id`
pour la traçabilité, mais ne contribue plus à l'occupation.

Ce compteur est distinct de la présence physique du paquet : ses événements
portent `occupancy_delta=+1` à l'entrée et `-1` à la sortie du hub. Delivery
conserve ces valeurs dans l'historique sans les appliquer à ses places tenues.
L'affectation repose sur les places tenues. La détection calcule la
présence physique et peut faire passer le hub à `SATURATED` selon l'[ADR 0003](0003-saturation-des-hubs.md).

## Affectation et atomicité

À la création, choisir le premier hub `LOCAL`, `assignable`, ayant une place,
par `hub_id` croissant. Ce choix déterministe n'est pas un calcul de distance
ni un équilibrage de charge. `HUB-TEST-10` est non affectable automatiquement.
La sélection et l'incrément sont dans une seule instruction `UPDATE` avec une
sous-requête. Le prédicat `occupied < capacity` est répété dans le `WHERE`
externe : un concurrent perdant obtient zéro ligne, pas une violation de
contrainte. Le verrou de sélection utilise `FOR UPDATE OF candidate`, sans `SKIP LOCKED` :
une création attend qu'un hub verrouillé soit libéré au lieu de confondre
contention et absence de capacité. L'UPDATE externe garde sa condition de
capacité et PostgreSQL réévalue le candidat après attente. Ce choix privilégie
l'utilisation des places disponibles ; il peut augmenter la latence sous
contention. `SKIP LOCKED` est écarté car il créait des expéditions sans hub alors
qu'un hub verrouillé avait encore des places. Si aucun hub n'a de place,
l'expédition reste sans hub ; une affectation ultérieure relève de la détection de saturation (ADR 0003).

L'affectation explicite utilise aussi `UPDATE ... SET occupied = occupied + 1
WHERE hub_id = :h AND occupied < capacity`. La place manuelle ou le rattachement
de l'expédition est écrit dans la même transaction. Les contraintes
`CHECK (occupied >= 0)` et `CHECK (occupied <= capacity)` restent actives.
La libération terminale est un décrément SQL conditionnel dans la transaction
de l'événement ; un compteur incohérent provoque un échec et un rollback.

## Source de vérité et reconstruction

La table d'état est la source de l'occupation courante ; ses écritures sont
transactionnelles avec les lignes qui justifient les places. La reconstruction
se fait pendant une maintenance coordonnée, sans affectation concurrente :

```sql
UPDATE delivery.hub_occupancy AS o
SET occupied = (
    SELECT count(*) FROM delivery.shipments AS s
    WHERE s.hub_id = o.hub_id AND s.status NOT IN ('DELIVERED', 'RETURNED')
) + (
    SELECT count(*) FROM delivery.hub_manual_places AS p WHERE p.hub_id = o.hub_id
), updated_at = now();
```

Le seed applique cette formule aux seuls hubs de départ. Il enlève d'abord les
places manuelles de `HUB-TEST-10` et détache les expéditions de ce hub, puis
reconstruit les compteurs et rétablit `OPEN`. Il refuse de tourner hors `local`.
Les lignes du jeu de démonstration restent séparées par leur provenance.
Une reconstruction dépassant la capacité échoue sur le CHECK : elle ne tronque
pas le compteur et ne masque pas une incohérence.

## Historique, répétitions et retards

Un événement est sérialisé par `event_id`, puis l'expédition est verrouillée.
Dédoublonnage global dans `processed_events`, transition, historique et effet
sur l'occupation partagent une transaction. La réponse du premier traitement
est conservée : succès, refus ou expédition inconnue. Kafka valide son décalage
uniquement après le commit ; une nouvelle lecture rejoue la première réponse.
La clé composite de l'historique partitionné ne suffit pas à dédoublonner un
identifiant dont l'horodatage changerait.

La machine à états refuse une transition non autorisée depuis l'état courant,
même si l'événement est ancien. Un refus est définitif : un événement arrivé
trop tôt ne sera pas réappliqué après une autre transition. Le désordre peut
donc laisser une expédition en retard, voire bloquer toute la suite de sa
chaîne. `UNKNOWN_SHIPMENT` est aussi définitif : un message reçu avant la
création de l'expédition reste perdu, même si celle-ci existe lors du rejeu.
L'historique accepté se lit par date métier, puis par ordre d'application.

## Conséquences

Une expédition garde sa capacité entre les tentatives et peut revenir au hub
sans prendre une seconde place. L'affectation peut refuser un hub qui a encore
de la place physique quand toutes ses places sont réservées. À l'inverse,
le statut `SATURATED` empêche d'utiliser les places encore réservables.

Les transactions empêchent de dépasser la capacité sous concurrence, au prix
d'une attente possible sur le verrou. En maintenance, les expéditions ouvertes
et les places manuelles permettent de reconstruire le compteur et de détecter
un écart avec la capacité déclarée.

## Alternatives écartées à citer à l'oral

Compter uniquement la présence physique laisserait d'autres expéditions prendre
la place entre une sortie pour livraison et une nouvelle tentative : son retour
pourrait alors manquer de capacité. Les places tenues évitent ce refus, au prix
d'une occupation réservée plus élevée que la présence physique.

Un tampon de réordonnancement et une reprise des événements inconnus offriraient
une meilleure convergence avec le transporteur, mais changeraient la politique
de rejet et demanderaient une borne d'attente. Ils sont écartés ; aucun
délai métier n'est inventé. Le calcul d'occupation par fenêtre, la saturation et
le report vers un voisin restent hors périmètre de cette étape.
