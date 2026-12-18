# Présence et saturation des hubs

Le job Spark lit `shipments.events` depuis Kafka. Il ajoute les entrées et soustrait les sorties pour maintenir la présence physique de chaque hub dans `realtime.hub_presence`. Il lit la capacité dans `delivery.hub_occupancy`. Il publie une alerte `HubSaturationAlert.v1` dans `hubs.alerts`, avec le hub pour clé, au premier lot où la présence atteint ou dépasse le seuil. Le service de livraison passe alors le hub à `SATURATED` et détourne les nouvelles affectations. La redescente sous le seuil réarme l'alerte côté job, mais le hub reste `SATURATED` dans le service de livraison : seul le seed le remet à `OPEN`. Le seed du service de livraison remet tous les hubs à `OPEN` ; celui du calcul temps réel ne réarme que le hub de démonstration `HUB-TEST-10` (présence, état d'alerte, fenêtres). Un autre hub saturé redevient donc affectable alors que le job le tient encore pour saturé, sans nouvelle alerte tant que sa présence ne redescend pas sous le seuil : limite assumée.

## Exécution et configuration

`make up` active les profils `core` et `stream`. Le job attend PostgreSQL, Kafka et Delivery. Il crée les deux topics s'ils manquent, avec une partition et une réplique. L'image utilise Python 3.12.10, PySpark 3.5.8 et Temurin 17.0.14. Elle embarque les JAR Kafka vérifiés à la construction. Spark s'exécute localement avec deux threads, quatre partitions de shuffle et une interface web désactivée.

| Variable | Défaut Compose | Rôle |
| --- | --- | --- |
| `KAFKA_BOOTSTRAP_SERVERS` | `kafka:9092,kafka-2:9092,kafka-3:9092` | Adresse Kafka |
| `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB` | `postgres`, `5432`, `market` | Connexion PostgreSQL |
| `REALTIME_DB_PASSWORD` | Obligatoire | Mot de passe du rôle `realtime_svc` |
| `HUB_SATURATION_THRESHOLD` | `0.90` | Seuil de saturation, hypothèse |
| `HUB_WINDOW_MINUTES` | `5` | Durée de la fenêtre fixe, hypothèse |
| `HUB_WATERMARK_MINUTES` | `10` | Retard toléré sur l'heure de l'événement, hypothèse |
| `HUB_MAX_FUTURE_MINUTES` | `60` | Avance maximale de l'horodatage sur l'heure du lot, hypothèse |
| `CHECKPOINT_DIR` | `/checkpoints/hub-presence` | État et offsets de la requête |
| `STREAM_MAX_OFFSETS_PER_TRIGGER` | `10000` | Limite de lecture Kafka par micro-lot |

La pile complète avec Spark demande environ 7 Go de mémoire allouée à Docker, d'après la somme des `mem_limit`. Le conteneur Spark a utilisé environ 550 Mo lors d'un lot de 60 événements. Sa limite est de 2 Go, dont 1 Gio de tas pour le driver.

## Fenêtres et reprise

Le sujet demande des fenêtres. Chaque lot comptabilise ses entrées et sorties dans des fenêtres fixes non glissantes sur `occurred_at` et conserve la présence cumulée au moment de chaque mise à jour de fenêtre. Un hub sans capacité positive conserve son cumul. Un cumul négatif est aussi conservé et ne déclenche jamais d'alerte.

Le watermark écarte les arrivées trop anciennes et borne l'état du dédoublonnage Spark. Il est global, persiste au redémarrage et peut avancer après un événement daté dans le futur : la borne `HUB_MAX_FUTURE_MINUTES` plafonne cette avance à `HUB_MAX_FUTURE_MINUTES` moins `HUB_WATERMARK_MINUTES` (environ 50 minutes avec les valeurs par défaut), pendant lesquelles les événements réels plus anciens que le watermark sont écartés sans être comptés. Un rejeu plus ancien que le watermark est écarté. Les fenêtres sont calculées dans `foreachBatch` et mises à jour à chaque lot qui les touche.

Avant le watermark, le job écarte et compte dans `malformed_rows` les événements qui dépassent l'avance maximale configurée et les identifiants de hub présents qui sont vides ou dépassent 64 caractères ou 64 octets UTF-8. Le contrôle de l'horodatage autorise le rejeu d'événements anciens tant que le watermark les admet.

Kafka est lu au moins une fois. On vise l'exactly-once de bout en bout par idempotence. L'inscription d'un `event_id` et ses effets en base sont atomiques. Au rejeu, seuls les nouveaux identifiants alimentent les cumuls, fenêtres et franchissements. Les alertes sont publiées après la validation de la transaction. Une interruption avant l'enregistrement de l'acquittement peut republier la même alerte. Delivery la dédoublonne par son identifiant stable.

Conserver ensemble les volumes du checkpoint Spark et de PostgreSQL. Un checkpoint conservé avec une base neuve ferait reprendre la requête après les événements nécessaires à la reconstruction des tables. `docker compose --profile core --profile stream down -v` supprime les deux volumes ainsi que les autres volumes Compose du projet.

Si le volume Kafka est remis à zéro seul, Spark redémarre en boucle en essayant de reprendre aux offsets conservés. Pour reprendre, supprimer également le volume `spark-checkpoints`. Le script `02-realtime.sql` initialise les tables et leurs contraintes uniquement à la création du volume PostgreSQL.

## Mesures

Chaque lot non vide écrit dans `realtime.stream_progress` et dans le journal JSON. Les mesures couvrent les lignes reçues, les débits d'entrée et de traitement, la durée du déclenchement, le nombre de messages Kafka encore à lire et les lignes mal formées écartées avant tout calcul. Le pouls est actualisé aussi pendant l'attente de nouvelles données.

Le pilote expose ses métriques Prometheus sur `http://spark-streaming:9108/metrics` dans le réseau Docker. Après le premier lot non vide, il publie les offsets Kafka de fin de lot par topic et partition, y compris lors des lots vides suivants. Pendant un arrêt de Spark, le retard reste calculable à partir du dernier offset traité collecté par Prometheus et de l'offset courant de Kafka. L'écriture Delta sur MinIO relève du pipeline de données.

Le cas secondaire du retard d'expédition et l'affectation ultérieure des expéditions restées sans hub sont reportés.
