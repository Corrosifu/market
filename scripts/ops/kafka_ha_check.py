"""Démontre qu'un cluster Kafka à 3 brokers survit à la perte d'un broker sans perdre de message.

Prérequis : pile core démarrée. Écrit 100 messages, arrête le broker qui dirige la partition, en écrit 100 autres,
relit tout (200 attendus), puis redémarre le broker et supprime le sujet de test.
"""
import subprocess
import sys
import time

BROKERS = {1: "kafka", 2: "kafka-2", 3: "kafka-3"}
TOPIC = "essai.ha"
BIN = "/opt/kafka/bin"
BOOTSTRAP = "kafka:9092,kafka-2:9092,kafka-3:9092"


def compose(*args: str, stdin: str | None = None, check: bool = True) -> str:
    result = subprocess.run(["docker", "compose", *args], input=stdin, capture_output=True, text=True, check=False)
    if check and result.returncode:
        sys.exit(f"échec : docker compose {' '.join(args)}\n{result.stderr}")
    return result.stdout


def kafka(node: str, script: str, *args: str, stdin: str | None = None, check: bool = True) -> str:
    return compose("exec", "-T", node, f"{BIN}/{script}", "--bootstrap-server", BOOTSTRAP, *args, stdin=stdin, check=check)


def produce(node: str, start: int, end: int) -> None:
    kafka(node, "kafka-console-producer.sh", "--topic", TOPIC, "--producer-property", "acks=all",
          stdin="".join(f"{n}\n" for n in range(start, end + 1)))


def leader() -> int:
    for line in kafka("kafka", "kafka-topics.sh", "--describe", "--topic", TOPIC).splitlines():
        if "Leader:" in line:
            return int(line.split("Leader:")[1].split()[0])
    sys.exit("direction de la partition introuvable")


def main() -> None:
    kafka("kafka", "kafka-topics.sh", "--create", "--topic", TOPIC, "--partitions", "1", "--replication-factor", "3",
          check=False)
    produce("kafka", 1, 100)
    victim = leader()
    print(f"broker qui dirige la partition : {BROKERS[victim]} ; arrêt")
    compose("stop", BROKERS[victim])
    survivor = next(name for node, name in BROKERS.items() if node != victim)
    try:
        time.sleep(12)
        print(f"nouvelle direction : broker {kafka(survivor, 'kafka-topics.sh', '--describe', '--topic', TOPIC).split('Leader:')[1].split()[0]}")
        produce(survivor, 101, 200)
        lus = kafka(survivor, "kafka-console-consumer.sh", "--topic", TOPIC, "--from-beginning", "--timeout-ms", "8000",
                    check=False).split()
    finally:
        compose("start", BROKERS[victim])
        time.sleep(10)
        kafka("kafka", "kafka-topics.sh", "--delete", "--topic", TOPIC, check=False)
    print(f"messages relus : {len(set(lus))} sur 200")
    sys.exit(0 if len(set(lus)) == 200 else 1)


if __name__ == "__main__":
    main()
