FROM eclipse-temurin:17.0.14_7-jre AS java

FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS jars
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /download
COPY infra/spark/kafka-jars.sha256 infra/spark-batch/delta-s3-jars.sha256 ./
RUN cat delta-s3-jars.sha256 kafka-jars.sha256 | tr -d '\r' > jars.sha256 \
    && mkdir /jars \
    && while read -r checksum artifact; do \
         mkdir -p "$(dirname "$artifact")" && \
         curl -fsSL --proto '=https' --tlsv1.2 --retry 3 \
           "https://repo.maven.apache.org/maven2/$artifact" -o "$artifact" || exit 1; \
       done < jars.sha256 \
    && sha256sum --check --strict jars.sha256 \
    && find io org com -name '*.jar' -exec cp -t /jars {} +

FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS batch
# Correctifs Debian publiés après la base épinglée (CVE-2026-53613 util-linux, CVE-2026-136270 glibc) ; à retirer quand la base les contient.
RUN apt-get update \
    && apt-get install -y --no-install-recommends --only-upgrade libc6 libc-bin bsdutils libblkid1 libmount1 libsmartcols1 libuuid1 mount util-linux util-linux-extra \
    && rm -rf /var/lib/apt/lists/*
ENV JAVA_HOME=/opt/java/openjdk \
    PATH=/opt/java/openjdk/bin:$PATH \
    PYSPARK_PYTHON=/usr/local/bin/python \
    PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    SPARK_JARS_DIR=/opt/spark-jars \
    SPARK_LOCAL_IP=127.0.0.1
COPY --from=java /opt/java/openjdk /opt/java/openjdk
COPY --from=jars /jars/ /opt/spark-jars/
RUN pip install --no-cache-dir 'pyspark==3.5.8' 'delta-spark==3.3.2' 'pyyaml==6.0.3' \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin spark
WORKDIR /app
COPY data/spark_jobs/batch/src/ src/
COPY data/quality/ data/quality/
COPY data/lakehouse/ data/lakehouse/

FROM batch AS test
RUN pip install --no-cache-dir 'pytest==9.2.0' 'ruff==0.17.5' 'mypy==2.4.1' \
    'deltalake==1.7.0' 'pyarrow==26.0.1'
USER spark

FROM batch AS runtime
USER spark
CMD ["python", "-m", "market_batch"]
