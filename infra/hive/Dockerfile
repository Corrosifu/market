FROM python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db AS downloads
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /download
COPY infra/hive/postgres-jdbc.sha256 infra/spark-batch/delta-s3-jars.sha256 ./
RUN { cat postgres-jdbc.sha256; grep -E ' (org/apache/hadoop/hadoop-aws|com/amazonaws/aws-java-sdk-bundle)/' delta-s3-jars.sha256; } \
      | tr -d '\r' > jars.sha256 \
    && mkdir /jars \
    && while read -r checksum artifact; do \
         mkdir -p "$(dirname "$artifact")" && \
         curl -fsSL --proto '=https' --tlsv1.2 --retry 3 --connect-timeout 30 --max-time 900 \
           "https://repo.maven.apache.org/maven2/$artifact" -o "$artifact" || exit 1; \
       done < jars.sha256 \
    && sha256sum --check --strict jars.sha256 \
    && find org com -name '*.jar' -exec cp -t /jars {} +

# Le Hadoop 3.1.0 de l'image amont ne correspond pas aux jars S3A du projet.
RUN curl -fsSL --proto '=https' --tlsv1.2 --retry 3 --connect-timeout 30 --max-time 900 \
      https://archive.apache.org/dist/hadoop/common/hadoop-3.3.4/hadoop-3.3.4.tar.gz \
      -o hadoop.tar.gz \
    && echo 'ca5e12625679ca95b8fd7bb7babc2a8dcb2605979b901df9ad137178718821097b67555115fafc6dbf6bb32b61864ccb6786dbc555e589694a22bf69147780b4  hadoop.tar.gz' | sha512sum --check --strict \
    && mkdir /hadoop \
    && tar -xzf hadoop.tar.gz -C /hadoop --strip-components=1 \
      hadoop-3.3.4/bin hadoop-3.3.4/etc hadoop-3.3.4/libexec \
      hadoop-3.3.4/share/hadoop/common hadoop-3.3.4/share/hadoop/hdfs \
      hadoop-3.3.4/share/hadoop/mapreduce hadoop-3.3.4/share/hadoop/yarn \
      --exclude='*/sources' --exclude='*/jdiff' --exclude='*-tests.jar' \
    && rm hadoop.tar.gz

FROM apache/hive:3.1.3@sha256:d102ba29ad07e93c303894896203a80b903c0001d80221f1cb9fea92dcac06e4
ENV HADOOP_HOME=/opt/hadoop-3.3.4 \
    HADOOP_CONF_DIR=/opt/hadoop-3.3.4/etc/hadoop \
    PATH=/opt/hadoop-3.3.4/bin:$PATH \
    HADOOP_HEAPSIZE=512
COPY --from=downloads /hadoop/ /opt/hadoop-3.3.4/
COPY --from=downloads /jars/ /opt/hive/lib/
COPY infra/hive/hive-site.xml /opt/hive/conf/hive-site.xml
COPY infra/hive/entrypoint.sh /opt/market-hive-entrypoint.sh
USER root
# Adapte le dump au schéma dédié et à PostgreSQL 16, en gardant les droits du projet.
RUN install -d -o hive -g hive /home/hive \
    && sed -i -e 's/^SET search_path = public, pg_catalog;$/SET search_path = hive_svc, pg_catalog;/' \
              -e '/^SET default_with_oids = false;$/d' \
              -e '/^REVOKE ALL ON SCHEMA public FROM PUBLIC;$/d' \
              -e '/^GRANT ALL ON SCHEMA public TO PUBLIC;$/d' \
         /opt/hive/scripts/metastore/upgrade/postgres/hive-schema-3.1.0.postgres.sql
USER hive
ENTRYPOINT ["/bin/bash", "/opt/market-hive-entrypoint.sh"]
CMD []
