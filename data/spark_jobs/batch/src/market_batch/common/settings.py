import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self


@dataclass(frozen=True, slots=True)
class Settings:
    kafka_bootstrap_servers: str = "kafka:9092"
    s3_endpoint: str = "http://minio:9000"
    hive_metastore_uri: str = "thrift://hive-metastore:9083"
    demo_data_dir: Path = Path("data/demo/.cache")
    data_dictionary_path: Path = Path("docs/architecture/data-dictionary.md")
    pseudonymization_key: str = field(default="", repr=False)
    spark_jars_dir: Path | None = None

    @classmethod
    def from_env(cls) -> Self:
        spark_jars_dir = os.getenv("SPARK_JARS_DIR")
        return cls(
            kafka_bootstrap_servers=os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092"),
            s3_endpoint=os.getenv("S3_ENDPOINT", "http://minio:9000"),
            hive_metastore_uri=os.getenv("HIVE_METASTORE_URI", "thrift://hive-metastore:9083"),
            demo_data_dir=Path(os.getenv("DEMO_DATA_DIR", "data/demo/.cache")),
            data_dictionary_path=Path(os.getenv("DATA_DICTIONARY_PATH", "docs/architecture/data-dictionary.md")),
            pseudonymization_key=os.getenv("PSEUDONYMIZATION_KEY", ""),
            spark_jars_dir=Path(spark_jars_dir) if spark_jars_dir else None,
        )
