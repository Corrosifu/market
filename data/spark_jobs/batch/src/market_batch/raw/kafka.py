"""Ingestion batch des messages Kafka, sans interpréter leur contenu."""

import json
import logging
from collections.abc import Callable

from delta.tables import DeltaTable
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

KafkaRead = Callable[[str, dict[int, int]], DataFrame | None]
_LOGGER = logging.getLogger(__name__)


def _partitions(spark: SparkSession, brokers: str, topic: str) -> list[int]:
    # Le client Kafka est déjà livré avec le connecteur Spark dans l'image batch.
    jvm = spark.sparkContext._jvm
    if jvm is None:
        raise RuntimeError("La JVM Spark est indisponible")
    properties = jvm.java.util.Properties()
    properties.setProperty("bootstrap.servers", brokers)
    properties.setProperty("default.api.timeout.ms", "30000")
    client = jvm.org.apache.kafka.clients.admin.AdminClient.create(properties)
    try:
        topics = jvm.java.util.Collections.singletonList(topic)
        try:
            info = client.describeTopics(topics).allTopicNames().get().get(topic)
        except Exception as error:  # py4j enveloppe l'exception Java
            if "UnknownTopicOrPartitionException" in str(error):
                return []
            raise
        return [int(partition.partition()) for partition in info.partitions()]
    finally:
        client.close()


def read_kafka(spark: SparkSession, brokers: str, topic: str, next_offsets: dict[int, int]) -> DataFrame | None:
    reader = (
        spark.read.format("kafka")
        .option("kafka.bootstrap.servers", brokers)
        .option("endingOffsets", "latest")
        .option("failOnDataLoss", "true")
    )
    partitions = _partitions(spark, brokers, topic)
    if not partitions:
        if next_offsets:
            raise ValueError(f"Le topic déjà ingéré est absent de Kafka : {topic}")
        return None  # topic pas encore créé : rien à ingérer
    if next_offsets.keys() - set(partitions):
        raise ValueError(f"Des partitions déjà ingérées sont absentes de Kafka : {topic}")
    # Spark exige un offset pour chaque partition assignée. -2 signifie earliest.
    starts = {topic: {partition: next_offsets.get(partition, -2) for partition in partitions}}
    return reader.option("assign", json.dumps({topic: partitions})).option("startingOffsets", json.dumps(starts)).load()


def ingest_topic(spark: SparkSession, topic: str, destination: str, read: KafkaRead) -> None:
    table = DeltaTable.forPath(spark, destination) if DeltaTable.isDeltaTable(spark, destination) else None
    next_offsets = {}
    if table is not None:
        maxima = table.toDF().groupBy("partition").agg(F.max("offset").alias("last_offset"))
        next_offsets = {row.partition: row.last_offset + 1 for row in maxima.collect()}

    raw_messages = read(topic, next_offsets)
    if raw_messages is None:
        _LOGGER.warning("Topic absent, rien à ingérer : %s", topic)
        return

    incoming = raw_messages.select(
        "topic",
        "partition",
        "offset",
        F.col("key").cast("string").alias("key"),
        F.col("value").cast("string").alias("value"),
        F.col("timestamp").alias("kafka_timestamp"),
        F.current_timestamp().alias("ingested_at"),
    )
    if table is None:
        (
            incoming.write.format("delta")
            .option("delta.appendOnly", "true")
            .option("delta.isolationLevel", "Serializable")
            .save(destination)
        )
        return

    (
        table.alias("stored")
        .merge(
            incoming.alias("incoming"),
            "stored.topic = incoming.topic AND stored.partition = incoming.partition "
            "AND stored.offset = incoming.offset",
        )
        .whenNotMatchedInsertAll()
        .execute()
    )
