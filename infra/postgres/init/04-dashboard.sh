#!/bin/sh
set -eu

if [ -n "${DASHBOARD_DB_PASSWORD:-}" ]; then
  psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set ON_ERROR_STOP=1 <<'SQL'
\getenv dashboard_pw DASHBOARD_DB_PASSWORD
BEGIN;
CREATE ROLE dashboard_svc LOGIN PASSWORD :'dashboard_pw';
ALTER ROLE dashboard_svc IN DATABASE market SET search_path = realtime;
GRANT CONNECT ON DATABASE market TO dashboard_svc;
GRANT USAGE ON SCHEMA realtime TO dashboard_svc;
GRANT SELECT ON realtime.stream_progress, realtime.hub_occupancy_window TO dashboard_svc;
COMMIT;
SQL
fi
