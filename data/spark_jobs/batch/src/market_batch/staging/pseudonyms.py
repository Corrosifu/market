"""Calcule les pseudonymes client sur le driver et joint le résultat dans Spark."""

import hashlib
import hmac

from pyspark.sql import DataFrame
from pyspark.sql import functions as F


def pseudonymize(orders: DataFrame, key: bytes) -> DataFrame:
    if not key:
        raise ValueError("PSEUDONYMIZATION_KEY est obligatoire pour staging.")
    customers = orders.select("customer_id").where(F.col("customer_id").isNotNull()).distinct()
    mapping = [
        (row.customer_id, hmac.new(key, row.customer_id.encode("utf-8"), hashlib.sha256).hexdigest())
        for row in customers.collect()
    ]
    pseudonyms = orders.sparkSession.createDataFrame(mapping, "customer_id string, customer_pseudo_id string")
    return orders.join(pseudonyms, "customer_id", "left").drop("customer_id")
