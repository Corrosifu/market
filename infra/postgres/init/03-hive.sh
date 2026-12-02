#!/bin/sh
set -eu

# PostgreSQL peut aussi servir une installation sans catalogue Hive.
if [ -n "${HIVE_DB_PASSWORD:-}" ]; then
  psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set ON_ERROR_STOP=1 <<'SQL'
\getenv hive_pw HIVE_DB_PASSWORD
BEGIN;
CREATE ROLE hive_svc LOGIN PASSWORD :'hive_pw';
CREATE SCHEMA hive_svc AUTHORIZATION hive_svc;
ALTER ROLE hive_svc IN DATABASE market SET search_path = hive_svc;
GRANT CONNECT ON DATABASE market TO hive_svc;
COMMIT;
SQL
fi
