# 0003. Mesurer la saturation par la présence physique

- Statut : accepté
- Date : 2026-11-26

## Contexte

La livraison doit détourner les nouvelles affectations lorsqu'un hub est saturé. Les transporteurs déclarent les entrées et sorties de colis dans les événements `ShipmentStatusChanged`. Ils peuvent transmettre ces événements avec retard ou les renvoyer.

## Options étudiées

| Option | Avantages | Inconvénients |
| --- | --- | --- |
| Places tenues par l'affectation | Mesure immédiate des engagements de livraison | Une place peut être tenue bien avant l'arrivée du colis |
| Solde des entrées et sorties de la dernière fenêtre | Mesure simple de l'activité récente | Les colis déjà présents disparaissent du calcul à la fenêtre suivante |
| Cumul des entrées et sorties distinctes depuis le début du flux | Représente la présence physique déclarée | Dépend de la qualité des événements et de la continuité du cumul |
| Capacité recopiée dans les événements | Préserve l'isolation des schémas | Un événement retardé ou rejoué peut transporter une capacité périmée |

## Décision

La saturation utilise la somme des `occupancy_delta` par hub, avec une seule contribution par `event_id`. Le rapport entre présence et capacité déclenche une alerte au franchissement ascendant du seuil configuré. Un hub sans capacité positive conserve son cumul, sans fenêtre ni alerte. Un solde négatif est conservé tel quel et ne déclenche jamais de saturation.

Le rôle `realtime_svc` lit la capacité courante dans `delivery.hub_occupancy`. Ce droit en lecture seule porte sur les deux colonnes `hub_id` et `capacity`. C'est le seul accès croisé du projet et l'unique exception au principe « un schéma par service ». L'option « capacité recopiée dans les événements » est écartée, car la valeur pourrait être périmée à la réception ou au rejeu.

Les places tenues restent la mesure utilisée pour l'affectation (ADR 0002). Une alerte fait passer le hub à `SATURATED` dans le service de livraison. L'affectation explicite ou automatique refuse alors le hub, même si des places tenues restent libres. La redescente réarme le franchissement dans le job. La remise à `OPEN` relève du seed.

## Conséquences

Le watermark borne l'état du dédoublonnage par `event_id` et écarte les événements plus anciens que lui. Chaque lot compte, par hub et par fenêtre de l'heure de l'événement, les entrées et les sorties, écrites avec la présence cumulée au moment du lot. Le watermark ne ferme ni n'émet de fenêtre, car le calcul se fait dans `foreachBatch`. Le watermark est global et persiste dans le checkpoint. Un rejeu d'événements anciens après des événements récents est entièrement écarté s'ils précèdent le watermark.

La traversée de compatibilité (Kafka, Spark et PostgreSQL avec Python 3.12.10, PySpark 3.5.5 à l'époque, 3.5.8 depuis S8, et Temurin 17.0.14) n'a demandé aucune exception à la stack. Le retour à `OPEN` d'un hub saturé relève du seed ; celui du service de livraison remet tous les hubs à `OPEN`, celui du calcul temps réel ne réarme que `HUB-TEST-10`, ce qui est une limite assumée de la démonstration.

Le modèle suppose un Kafka de confiance, sans authentification (cluster de 3 brokers, voir l'[ADR 0018](0018-haute-disponibilite.md)). Tout producteur de `shipments.events` peut influer sur la présence. Un événement daté dans le futur avance le watermark dans le checkpoint, et cette avance persiste au redémarrage. Le rejet des horodatages au-delà de `HUB_MAX_FUTURE_MINUTES` la plafonne à `HUB_MAX_FUTURE_MINUTES` moins `HUB_WATERMARK_MINUTES` (environ 50 minutes avec les valeurs par défaut) : les événements réels plus anciens que le watermark sont écartés pendant ce temps, sans être comptés. Pour remettre le watermark à zéro, supprimer le volume `spark-checkpoints` ; le job repart alors du début du topic, ce qui est sans effet sur les cumuls puisque l'ingestion est idempotente.

Kafka est lu au moins une fois. On vise l'exactly-once de bout en bout par idempotence. PostgreSQL enregistre les identifiants ingérés, les cumuls et l'alerte dans la même transaction. Un arrêt entre la publication Kafka et son acquittement dans PostgreSQL peut republier l'alerte avec le même identifiant. Le service de livraison dédoublonne cet identifiant. Les numéros de franchissement restent croissants après le seed.

Le seuil de 90 %, la fenêtre fixe de cinq minutes et le watermark de dix minutes sont des hypothèses configurables.

## Alternative écartée à citer à l'oral

Les places tenues mesurent les engagements de livraison. La saturation doit réagir à la présence physique déclarée.

Recopier la capacité dans les événements ferait dépendre le calcul d'une valeur qui peut avoir changé depuis leur émission.
