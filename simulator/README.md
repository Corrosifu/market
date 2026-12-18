# Simulateur de transporteurs

Outil ponctuel qui publie uniquement dans Kafka. Aucun accès à une base, aucun
import d'un service, aucune dépendance d'exécution ajoutée au paquet préparé.
Les journaux utilisent `market_common.logging`, y compris ceux du client Kafka.

## Commandes

```sh
python -m market_simulator --scenario lifecycle --shipment <id> --seed 42
python -m market_simulator --scenario hub-burst --hub HUB-TEST-10 --occupancy 0.85
python -m market_simulator --scenario count --events 50 --duplicate-rate 0.2
python -m market_simulator --replay /data/event_deliveries.csv --speed 60
```

`--shipment` est répétable. Le cycle nominal publie `PICKING`, `PACKED`,
`HANDED_TO_CARRIER`, `IN_TRANSIT`, `AT_HUB`, `OUT_FOR_DELIVERY`, `DELIVERED` pour
chaque expédition ; pas de `CREATED`, déjà créé par l'API. La date UTC de départ
est celle du lancement, avec des microsecondes croissantes par statut.
Sans bruit, la publication est immédiate et ordonnée. Le hub est inconnu du
simulateur : `hub_id` est nul, il n'interroge aucun service. Les deltas physiques
sont +1 à `AT_HUB`, −1 à `OUT_FOR_DELIVERY`, 0 ailleurs.

Le scénario `hub-burst` publie des entrées `AT_HUB` de delta +1 pour
le hub indiqué. Le nombre d'entrées est le produit du taux demandé par la
capacité, arrondi au supérieur. `--capacity` vaut 10 par défaut. À partir
d'une présence nulle, l'exemple ajoute 9 colis à `HUB-TEST-10`. Ces
événements portent la date courante en UTC et des UUID d'expédition générés
par le simulateur.

`count` publie le nombre demandé d'événements distincts `IN_TRANSIT`,
datés en UTC à l'heure du lancement. Le hub et le delta d'occupation sont
nuls. Les doublons éventuels s'ajoutent au nombre donné par `--events`.

| Option | Défaut | Effet |
|---|---|---|
| `--duplicate-rate` | `0` | Probabilité 0..1 d'ajouter une copie par message source ; `1` double le flux |
| `--max-delay-seconds` | `0` | Retard aléatoire ajouté, fini et positif ou nul |
| `--shuffle` | désactivé | Mélange local reproductible, par blocs de 512 messages source |
| `--seed` | aléatoire | Graine des UUID des scénarios, des copies, des retards et du mélange |
| `--speed` | `60` | Division des intervalles d'arrivée du fichier, valeur finie strictement positive |

Les UUID v4 des scénarios viennent des bits du générateur à graine. Ils ne
sont jamais dérivés de l'expédition et du statut. Sans graine, un nouveau
lancement produit de nouveaux identifiants. Avec la même graine, ils se
répètent volontairement. La graine contrôle les choix aléatoires ; la date de
lancement reste celle de l'horloge. Les tests injectent une date fixe pour
comparer intégralement les messages. Deux générateurs séparés évitent que
changer le bruit modifie les UUID d'origine.

Une copie injectée garde toute l'enveloppe de l'original, dont `event_id`.
Le taux se mesure sur les messages source, pas sur le total augmenté : un taux
de 0,3 ajoute en moyenne 300 copies à 1 000 messages. Les copies déjà présentes
dans un fichier restent présentes, même avec un taux d'injection nul.

Les attentes se calculent depuis une horloge monotone, avec des échéances
absolues : le retard injecté ne s'additionne pas en dérive. Le mélange change
les messages occupant les créneaux de publication, en gardant leur rythme.
Il est volontairement local et borné en mémoire, pas une permutation uniforme
du fichier entier. Sans `--shuffle`, les retards ne changent pas l'ordre de
publication. Les latences du broker ou d'une machine chargée peuvent dépasser
le retard injecté : l'option ne promet pas un délai réseau maximal.

## Rejeu du paquet

Le fichier attendu a exactement les colonnes (leur ordre peut varier) :

```text
event_id,shipment_id,event_sequence,event_type,event_at,hub_id,occupancy_delta,provenance_kind,message_id,received_at,duplicate_copy,transport_delay_injected,arrival_sequence
```

Le simulateur ne télécharge ni n'extrait le paquet : lui fournir le CSV d'une
archive préalablement vérifiée par le chargeur. Il valide le fichier avant la
première publication, puis le trie par `arrival_sequence` (égalité départagée
par l'ordre dans le fichier), au moyen de blocs temporaires de 10 000 lignes
et d'une fusion. Cela évite de garder les centaines de milliers de messages
en mémoire. Les fichiers temporaires sont retirés en fin de traitement ou sur
une erreur, y compris lorsque la publication échoue.

Correspondance vers `ShipmentStatusChanged.v1` :

- `event_id = uuid5(NAMESPACE_URL, "market:shipment-event:" + event_id_source)` ;
  les copies de l'événement gardent donc le même UUID.
- `event_type = ShipmentStatusChanged`, `schema_version = 1`,
  `occurred_at = event_at` en UTC.
- `payload` contient `shipment_id`, `status = event_type` du CSV, `hub_id`,
  `occupancy_delta` dans −1/0/1 ou nul, et `source_event_id` d'origine.
- `message_id`, `received_at`, `duplicate_copy`, `transport_delay_injected`
  et `arrival_sequence` pilotent le rythme, le comptage et les journaux ; ils
  ne sont pas ajoutés à l'enveloppe métier. Les métadonnées par message sont
  journalisées au niveau DEBUG.

Les dates sans fuseau du paquet sont interprétées comme UTC (**hypothèse du
jeu**). `RETURN_PROCESSED` est ignoré et compté, sans créer un statut de plus.
Tout autre statut ou une ligne mal formée fait échouer le rejeu. La vitesse
utilise les écarts de `received_at`, et conserve les dates métier du fichier.
Avec le facteur 60, une minute de temps d'arrivée devient une seconde réelle ;
un paquet couvrant plusieurs mois peut donc durer longtemps. Choisir la vitesse
en fonction de la démonstration.

Le désordre peut provoquer des refus définitifs de transition dans `delivery`.
Un événement arrivé avant la création de son expédition est lui aussi refusé
définitivement : préparer le jeu avant le rejeu. Le simulateur ne corrige ni ne
réordonne ces événements pour le consommateur.

## Kafka, résultat et image

Configuration : `KAFKA_BOOTSTRAP_SERVERS` (défaut `kafka:9092,kafka-2:9092,kafka-3:9092` sur le réseau de
la pile ; sur l'hôte, utiliser l'adresse publiée du broker 1).

Topic `shipments.events`, clé UTF-8 `shipment_id`, producteur avec
`enable.idempotence=true` et `acks=all`. Le topic est créé à la volée par le
broker, sans commande de création séparée. La file du client est bornée à
10 000 messages ; sa pression est drainée par `poll`, avec un délai de 30 s.
La fin attend tous les accusés, au plus 30 s, et vérifie aussi les callbacks
d'erreur. Une erreur donne un code non nul et aucun résumé de succès.

La dernière ligne de sortie standard est le résumé JSON, après les accusés :

```json
{"published": 14, "duplicates": 7, "ignored": 0}
```

`duplicates` compte les messages marqués comme copies dans le fichier et les
copies injectées ; `ignored` compte les lignes `RETURN_PROCESSED`, pas leurs
identifiants uniques. La publication du lot n'est pas une transaction : après
un échec, certains messages peuvent déjà avoir été acceptés. Un rejeu du même
fichier conserve ses UUID ; `delivery` dédoublonne par identifiant. Livraison
au moins une fois, sans promesse « exactly-once ».

```sh
docker build -f simulator/Dockerfile -t market-simulator:dev .
docker run --rm --memory 256m --network market-s3dev_default \
  -e KAFKA_BOOTSTRAP_SERVERS=kafka:9092,kafka-2:9092,kafka-3:9092 market-simulator:dev \
  --scenario lifecycle --shipment <id> --seed 42
```

L'image copie les métadonnées de tous les membres de l'espace de travail et
le code `market_common`, installe le verrou sans le groupe dev, et tourne sous
UID 10001. Elle utilise `ENTRYPOINT ["python", "-m", "market_simulator"]` : les
options suivent le nom de l'image. Pour un rejeu, monter le répertoire du CSV
en lecture seule et donner son chemin dans le conteneur.

## Tests

`uv run --frozen python -m pytest simulator/tests -q` : générateur à date fixe,
horloge et attente virtuelles, faux producteur avec accusés contrôlés. Aucun
test unitaire ne dépend d'un service, d'une base, de Kafka ou d'une attente réelle.
