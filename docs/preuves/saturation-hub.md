# Preuve : saturation d'un hub (doublons, redémarrage, une seule alerte)

Exécutée le 2026-12-16 sous Linux (Spark 3.5.8 `local[2]` réel, PostgreSQL 16.8 jetable, image `market-spark-streaming`), parce que les tests Spark ne démarrent pas sous Windows (`HADOOP_HOME` introuvable). Aucun conteneur de la pile de démonstration n'a été touché ; seuls `ec1-pg` et `ec1-spark-test` (supprimés ensuite) et un réseau `ec1-net` ont existé.

Test : `data/spark_jobs/streaming/tests/test_saturation_proof.py` (4 tests, 4 passés, 37 s). Le vrai `start_query` (`pipeline.py` : dédoublonnage `dropDuplicatesWithinWatermark`, watermark) et le vrai `BatchStore` (`store.py`) sont utilisés. Le seuil vient de `Settings.from_environment`, jamais d'une constante du test. Hub de capacité 300.

## Ce qui est prouvé

| Scénario | Attendu | Observé |
|---|---|---|
| Seuil 0,90 : 270 identifiants distincts, dont 5 doublons dans le même fichier et 10 rejoués dans un lot ultérieur (285 lignes reçues au total) | présence 270, une alerte, `crossings = 1` | présence 270, une ligne dans `alert_outbox`, état `(saturé, 1)` ; identifiants enregistrés = identifiants attendus (comparaison d'ensembles) |
| Premier démarrage (269 identifiants, 5 doublons internes) | 274 lignes lues, 269 après dédoublonnage Spark, pas d'alerte | conforme (variante 0,85 : 259 lignes lues, 254 après dédoublonnage) |
| Arrêt puis redémarrage depuis le checkpoint, avec l'identifiant manquant et 10 rejeux | 11 lignes lues, 1 retenue | `lignes lues=11`, 1 ligne après dédoublonnage, alerte déclenchée une seule fois (`event_id` = `uuid5(market:hub-alert:HUB-LOC-1:1)`) |
| Arrêt brutal avant l'acquittement du lot, Spark rejoue le lot (même `batch_id` = 2) | aucun effet cumulé | lot rejoué `[2]`, état de la base identique |
| Rejeu complet des mêmes identifiants dans un nouveau fichier | aucune ligne neuve | `lignes lues=270`, 0 ligne après dédoublonnage, base identique |
| Variante seuil 0,85 (255 identifiants) | même comportement, seuil lu de la configuration | idem, alerte à 255 |
| Deux instances successives de `BatchStore` rejouant des lots déjà appliqués (redémarrage du pilote) | aucun effet | présence 270, 1 alerte, rejeux sans effet |
| **285 identifiants distincts + 15 doublons exacts, capacité 300, seuil 0,90, trois lots de 100 lignes** | présence 285, un seul franchissement (les 15 événements au-dessus du seuil de 270 ne créent pas d'alerte de plus) | présence 285, entrées 285, `(saturé, 1)`, 1 alerte ; rejeu complet des 300 lignes sans effet |

Mécanisme (à dire tel quel dans le dossier) : le dédoublonnage Spark (`pipeline.py:60`) limite les doublons proches ; la garantie vient de l'idempotence en base : `INSERT ... ON CONFLICT (event_id) DO NOTHING` (`store.py:98-103`) et une alerte par franchissement, `event_id` déterministe en `uuid5` (`store.py:185-197`), `processed_alerts` côté livraison. Ce n'est pas un « exactly-once » natif de bout en bout.

## Limites

- Les lots viennent de fichiers JSON lus en flux (même transformation que Kafka), pas d'un topic Kafka ; le lag Kafka et le débit ne sont pas mesurés ici.
- L'arrêt brutal est simulé en effaçant l'acquittement (`commits/`) du dernier lot, pas en tuant le conteneur `spark-streaming` de la pile.
- La suite côté livraison (hub marqué `SATURATED` puis exclu de `AUTO_ASSIGN`) n'est pas rejouée ici : voir `services/delivery/tests/test_consumer.py` et `test_assignments.py`.
- Spark en `local[2]`, une seule instance.
- Avant le correctif de réouverture (voir la dernière section), un hub saturé ne redevenait jamais `OPEN` dans le service `delivery`. Les mesures de cette section ont été faites avant ce correctif.

## Commande

Sous Linux ou dans un conteneur (PostgreSQL via `MARKET_STREAMING_TEST_DB_URL`, sinon testcontainers) :

```
python -m pytest data/spark_jobs/streaming/tests/test_saturation_proof.py -v -s
```

## Réouverture automatique d'un hub saturé (ajout du 2026-12-16)

Avant : un hub `SATURATED` ne revenait jamais à `OPEN` (seul le semis le remettait). Maintenant, `release_place` (libération d'une place quand une expédition atteint `DELIVERED` ou `RETURNED`) rouvre le hub dans la même transaction SQL quand `occupied < capacity × HUB_REOPEN_RATIO`.

- **Règle (hypothèse à valider avec l'encadrant)** : saturation à 90 % (alerte Spark), réouverture strictement sous 80 % (`HUB_REOPEN_RATIO`, défaut 0,80, bornes 0 à 1 exclues). L'écart de 10 points est l'hystérésis : un hub à 89 % qui libère une place ne rouvre pas, donc pas d'oscillation.
- **Ce qui est vérifié** : sur un PostgreSQL 16.8 jetable, 95 places occupées sur 100 puis 17 libérations : le hub reste `SATURATED` à 94 et à 80 (seuil strict), passe `OPEN` à 79 et reste `OPEN` ; un hub déjà `OPEN` n'est jamais modifié (`services/delivery/tests/integration/test_hub_reopen_postgres.py`, 2 passés). Le premier essai réel a **échoué** : le paramètre flottant était traité comme un entier et le seuil valait 100 % ; corrigé par un paramètre `numeric` exact (`Decimal`, sans arrondi flottant : un flottant 0,8 donnait 80,0000000000000044 et rouvrait le hub à 80 % pile, constaté lors d'un second essai réel). Un test unitaire avec le faux dépôt (`test_service.py`) couvre en plus le cas « 80 % : reste saturé ».
- **Limites** : la réouverture se fonde sur le compteur d'occupation du service delivery (places prises à l'affectation), alors que l'alerte Spark se fonde sur la présence mesurée dans le flux d'événements ; les deux mesures ne sont pas identiques. Spark continue de ne pas émettre d'événement de reprise : la réouverture est décidée par delivery seul. Les places prises manuellement (`hub_manual_places`) ne sont pas libérées par cette règle. Non testé sur la pile complète ni avec une vraie charge ; `HUB_REOPEN_RATIO` est transmis par le compose avec la valeur par défaut 0,80. La sortie des 2 tests PostgreSQL est conservée dans [reouverture-hub-sortie-pytest.txt](reouverture-hub-sortie-pytest.txt) (« 2 passed in 2.75s ») ; celle des 4 tests Spark n'a pas été conservée en fichier, seuls ses résultats sont rapportés ici. Aucune validation croisée n'impose que ce seuil reste sous le seuil de saturation du flux (90 %) : si on abaisse la saturation sous 80 %, l'hystérésis disparaît.
