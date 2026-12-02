from delta import configure_spark_with_delta_pip
from pyspark.sql import SparkSession

from market_batch.common.settings import Settings


def spark_builder(settings: Settings) -> SparkSession.Builder:
    """Prépare une session Delta/S3A. Le job catalogue peut activer Hive avant de l'ouvrir."""
    builder = (
        SparkSession.builder.master("local[2]")
        .appName("market-batch")
        .config("spark.driver.memory", "1g")
        .config("spark.eventLog.enabled", "false")
        .config("spark.ui.enabled", "false")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
        .config("spark.hadoop.fs.s3a.endpoint", settings.s3_endpoint)
        .config("spark.hadoop.fs.s3a.path.style.access", "true")
        .config(
            "spark.hadoop.fs.s3a.aws.credentials.provider",
            "com.amazonaws.auth.EnvironmentVariableCredentialsProvider",
        )
    )
    if settings.spark_jars_dir is None:
        builder = configure_spark_with_delta_pip(builder)
    else:
        jars = sorted(settings.spark_jars_dir.glob("*.jar"))
        if not jars:
            raise FileNotFoundError(f"Aucun jar Spark trouvé dans {settings.spark_jars_dir}")
        builder = builder.config("spark.jars", ",".join(str(jar.resolve()) for jar in jars))
    return builder
