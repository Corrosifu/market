import os

from py4j.protocol import Py4JJavaError  # type: ignore[import-untyped]
from pyspark.sql import DataFrame, SparkSession

from market_streaming.store import Message

SHIPMENTS_TOPIC = "shipments.events"
ALERTS_TOPIC = "hubs.alerts"
_TOPIC_EXISTS = "org.apache.kafka.common.errors.TopicExistsException"


class Kafka:
    def __init__(self, spark: SparkSession, bootstrap_servers: str) -> None:
        self._spark = spark
        self._bootstrap_servers = bootstrap_servers

    def ensure_topics(self) -> None:
        jvm = self._spark.sparkContext._jvm
        if jvm is None:
            raise RuntimeError("Passerelle Java de Spark indisponible")
        properties = jvm.java.util.Properties()
        properties.setProperty("bootstrap.servers", self._bootstrap_servers)
        admin_classes = jvm.org.apache.kafka.clients.admin
        admin = admin_classes.AdminClient.create(properties)
        try:
            replication_factor = int(os.environ.get("KAFKA_TOPIC_REPLICATION_FACTOR", "1"))
            topics = jvm.java.util.ArrayList()
            for name in (SHIPMENTS_TOPIC, ALERTS_TOPIC):
                topics.add(admin_classes.NewTopic(name, 1, replication_factor))
            results = admin.createTopics(topics).values()
            for name in (SHIPMENTS_TOPIC, ALERTS_TOPIC):
                try:
                    results.get(name).get(30, jvm.java.util.concurrent.TimeUnit.SECONDS)
                except Py4JJavaError as error:
                    cause = error.java_exception.getCause()
                    if cause is None or cause.getClass().getName() != _TOPIC_EXISTS:
                        raise
        finally:
            admin.close(jvm.java.time.Duration.ofSeconds(5))

    def read_shipments(self, max_offsets_per_trigger: int) -> DataFrame:
        return (
            self._spark.readStream.format("kafka")
            .option("kafka.bootstrap.servers", self._bootstrap_servers)
            .option("subscribe", SHIPMENTS_TOPIC)
            .option("startingOffsets", "earliest")
            .option("maxOffsetsPerTrigger", max_offsets_per_trigger)
            .load()
        )

    def publish(self, messages: list[Message]) -> None:
        (
            self._spark.createDataFrame(messages, "key string, value string")
            .write.format("kafka")
            .option("kafka.bootstrap.servers", self._bootstrap_servers)
            .option("topic", ALERTS_TOPIC)
            .save()
        )
