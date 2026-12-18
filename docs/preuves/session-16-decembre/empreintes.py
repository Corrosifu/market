"""Empreinte de contenu de chaque table du lac : effectif et somme de hachages des colonnes métier (ordre indifférent)."""
import json, re
from pyspark.sql import functions as F
from market_batch.common.settings import Settings
from market_batch.common.spark import spark_builder

TECH = re.compile(r"^(ingested_at|kafka_timestamp|run_at|quarantined_at|processed_at|computed_at)$")  # seuls les horodatages d'exécution sont exclus
TABLES = ["raw/shipments_events", "raw/orders_events", "raw/demo_delivery_events", "staging/shipment_events", "staging/orders",
          "staging/order_items", "curated/order_lines", "consumption/hub_daily_stats", "consumption/quality_report"]
spark = spark_builder(Settings.from_env()).getOrCreate()
spark.sparkContext.setLogLevel("ERROR")
sortie = {}
for t in TABLES:
    b, n = t.split("/")
    try:
        df = spark.read.format("delta").load(f"s3a://{b}/{n}")
    except Exception as e:
        sortie[t] = {"absente": type(e).__name__}
        continue
    cols = sorted(c for c in df.columns if not TECH.search(c))
    h = df.select(F.xxhash64(*[F.col(c).cast("string") for c in cols]).alias("h"))
    s = h.agg(F.count("*").alias("n"), F.sum(F.col("h").cast("decimal(38,0)")).cast("string").alias("s")).first()
    sortie[t] = {"lignes": s["n"], "somme_hachages": s["s"], "colonnes_metier": cols, "colonnes_exclues": sorted(set(df.columns) - set(cols))}
print("EMPREINTES=" + json.dumps(sortie, ensure_ascii=False))
spark.stop()
