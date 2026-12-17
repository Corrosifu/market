#!/usr/bin/env bash
# Prend les preuves du cluster Kafka à 3 brokers (pile core et stream démarrées). Sortie sur la sortie standard.
set -u
export MSYS_NO_PATHCONV=1
B=kafka:9092,kafka-2:9092,kafka-3:9092
K=/opt/kafka/bin
k() { docker compose exec -T kafka "$K/$1" --bootstrap-server "$B" "${@:2}"; }
say() { printf '\n== %s\n' "$*"; }

say "1. Quorum KRaft : trois votants"
k kafka-metadata-quorum.sh describe --status | grep -E "LeaderId|CurrentVoters|CurrentObservers" | sed 's/"directoryId": null, //g'

say "2. Sujets applicatifs : réplication 3, ISR complet"
k kafka-topics.sh --describe | grep -E "shipments.events|hubs.alerts" | sed 's/\t/  /g'

say "3. Perte d'un broker : 100 messages avant, arrêt du leader, 100 après, relecture (script make kafka-ha-check)"
python3 scripts/ops/kafka_ha_check.py

say "4. Limite : deux brokers perdus, les écritures acks=all sont refusées (min.insync.replicas=2), aucune perte silencieuse"
docker compose exec -T kafka "$K/kafka-topics.sh" --bootstrap-server "$B" --create --topic essai.limite --partitions 1 --replication-factor 3 >/dev/null 2>&1
docker compose stop kafka-2 kafka-3 >/dev/null 2>&1; sleep 15
echo "écriture avec 1 broker sur 3 (réponse du broker) :"
echo "message" | timeout 60 docker compose exec -T kafka "$K/kafka-console-producer.sh" --bootstrap-server kafka:9092 --topic essai.limite --producer-property acks=all --producer-property delivery.timeout.ms=20000 --producer-property request.timeout.ms=8000 2>&1 | grep -oE "NOT_ENOUGH_REPLICAS|NotEnoughReplicas[A-Za-z]*|Expiring [0-9]+ record\(s\)[^:]*" | sort -u | head -3
docker compose start kafka-2 kafka-3 >/dev/null 2>&1; sleep 30
echo -n "messages présents après le retour des brokers (le message refusé n'a pas été accepté) : "
docker compose exec -T kafka "$K/kafka-console-consumer.sh" --bootstrap-server "$B" --topic essai.limite --from-beginning --timeout-ms 8000 2>/dev/null | wc -l
echo "message" | docker compose exec -T kafka "$K/kafka-console-producer.sh" --bootstrap-server "$B" --topic essai.limite --producer-property acks=all 2>&1 | tail -1
echo -n "messages présents après une écriture à 3 brokers : "
docker compose exec -T kafka "$K/kafka-console-consumer.sh" --bootstrap-server "$B" --topic essai.limite --from-beginning --timeout-ms 8000 2>/dev/null | wc -l
docker compose exec -T kafka "$K/kafka-topics.sh" --bootstrap-server "$B" --delete --topic essai.limite >/dev/null 2>&1

say "5. Chaîne réelle avec un broker arrêté : rafale sur un hub, alerte sur hubs.alerts, hub saturé"
compte() { docker compose exec -T kafka "$K/kafka-console-consumer.sh" --bootstrap-server "$B" --topic hubs.alerts --from-beginning --timeout-ms 8000 2>/dev/null | wc -l; }
etat() { docker compose exec -T postgres psql -U postgres -d market -Atc "select hub_id||' : '||status||', '||occupied||' places sur '||capacity from delivery.hub_occupancy where hub_id='HUB-LOC-1'"; }
echo "avant : alertes sur hubs.alerts = $(compte) ; $(etat)"
docker compose stop kafka-2 >/dev/null 2>&1; sleep 10
echo "broker kafka-2 arrêté"
docker compose run --rm simulator --scenario hub-burst --hub HUB-LOC-1 --capacity 300 --occupancy 0.95 2>&1 | tail -1
sleep 45
echo "après : alertes sur hubs.alerts = $(compte) ; $(etat)"
docker compose start kafka-2 >/dev/null 2>&1; sleep 20

say "6. Cluster rétabli"
k kafka-topics.sh --describe | grep -E "shipments.events|hubs.alerts" | sed 's/\t/  /g'
