FROM eclipse-temurin:17.0.14_7-jre AS java

FROM python:3.12.10-slim AS jars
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

FROM python:3.12.10-slim
ENV JAVA_HOME=/opt/java/openjdk \
    PYSPARK_PYTHON=/usr/local/bin/python \
    PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    SPARK_LOCAL_IP=127.0.0.1 \
    PATH=/opt/java/openjdk/bin:$PATH
COPY --from=java /opt/java/openjdk /opt/java/openjdk
RUN pip install --no-cache-dir 'pyspark==3.5.5' 'psycopg[binary]==3.3.9' \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin spark \
    && install -d -o spark -g spark /checkpoints
COPY --from=jars /jars/ /usr/local/lib/python3.12/site-packages/pyspark/jars/
WORKDIR /app
COPY data/spark_jobs/streaming/src/ src/
USER spark
CMD ["python", "-m", "market_streaming"]
