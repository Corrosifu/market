#!/bin/bash
set -eu

: "${HIVE_DB_PASSWORD:?}" "${S3_ENDPOINT:?}"

# La version du schéma distingue une base neuve d'une base déjà initialisée.
# Une autre erreur (connexion, authentification, version) bloque le démarrage.
if schema_info=$(schematool -dbType postgres -info 2>&1); then
  schematool -dbType postgres -validate
elif grep -Fq 'Failed to get schema version, Cause:ERROR: relation "VERSION" does not exist' <<< "$schema_info"; then
  schematool -dbType postgres -initSchema
else
  printf '%s\n' "${schema_info}" >&2
  exit 1
fi

exec hive --service metastore
