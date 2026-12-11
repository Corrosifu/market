FROM eclipse-temurin:17.0.14_7-jre AS java

FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS jars
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /download
COPY infra/spark/kafka-jars.sha256 .
RUN mkdir /jars \
    && while read -r checksum artifact; do \
         mkdir -p "$(dirname "$artifact")" && \
         curl -fsSL --proto '=https' --tlsv1.2 --retry 3 \
           "https://repo.maven.apache.org/maven2/$artifact" -o "$artifact" || exit 1; \
       done < kafka-jars.sha256 \
    && sha256sum --check --strict kafka-jars.sha256 \
    && find org -name '*.jar' -exec cp -t /jars {} +

FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
# Correctifs Debian publiés après la base épinglée (CVE-2026-53613 util-linux, CVE-2026-136270 glibc) ; à retirer quand la base les contient.
RUN apt-get update \
    && apt-get install -y --no-install-recommends --only-upgrade libc6 libc-bin bsdutils libblkid1 libmount1 libsmartcols1 libuuid1 mount util-linux util-linux-extra \
    && rm -rf /var/lib/apt/lists/*
ENV JAVA_HOME=/opt/java/openjdk \
    PYSPARK_PYTHON=/usr/local/bin/python \
    PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    SPARK_LOCAL_IP=127.0.0.1 \
    PATH=/opt/java/openjdk/bin:$PATH
COPY --from=java /opt/java/openjdk /opt/java/openjdk
RUN pip install --no-cache-dir 'pyspark==3.5.8' 'psycopg[binary]==3.3.9' 'prometheus-client==0.26.0' \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin spark \
    && install -d -o spark -g spark /checkpoints
COPY --from=jars /jars/ /usr/local/lib/python3.12/site-packages/pyspark/jars/
WORKDIR /app
COPY data/spark_jobs/streaming/src/ src/
USER spark
CMD ["python", "-m", "market_streaming"]
