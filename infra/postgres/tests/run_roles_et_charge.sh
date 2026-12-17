#!/bin/bash
# Rejoue les scripts d'initialisation et les migrations sur un PostgreSQL jetable, puis lance :
#   1. check-isolation.sql (lecture du catalogue) ;
#   2. check_access.py (connexions réelles avec chaque rôle) ;
#   3. charge_auto_assign.py (charge concurrente de l'affectation de hub).
# Objets Docker : conteneur ec1-pg-roles (postgres:16.8-alpine, 400 Mo), réseau ec1-pg-net ; tout est supprimé à la
# sortie, même en cas d'échec. Les mots de passe sont générés ici, jamais affichés ni écrits.
# Le port 5432 est publié sur 127.0.0.1 seulement (port choisi par Docker) : les scripts Python tournent sur l'hôte.
# EC1_NEGATIVE=1 : contrôle négatif. Après les migrations, ajoute des droits en trop (en administrateur) et vérifie que
# check-isolation.sql et check_access.py les détectent (ils doivent alors échouer) ; la charge n'est pas lancée.
# Variable facultative : EC1_DOCKER_LOCK = dossier servant de verrou entre sessions (mkdir atomique, 3 min d'attente).
set -uo pipefail
export PYTHONIOENCODING=utf-8

root="$(cd "$(dirname "$0")/../../.." && pwd)"
container=ec1-pg-roles
network=ec1-pg-net
lock="${EC1_DOCKER_LOCK:-}"
have_lock=0

cleanup() {
  docker rm -f "$container" >/dev/null 2>&1
  docker network rm "$network" >/dev/null 2>&1
  if [ "$have_lock" = 1 ]; then rmdir "$lock" 2>/dev/null; fi
}
trap cleanup EXIT

if [ -n "$lock" ]; then
  for _ in $(seq 1 90); do
    if mkdir "$lock" 2>/dev/null; then have_lock=1; break; fi
    sleep 2
  done
  [ "$have_lock" = 1 ] || { echo "verrou $lock non obtenu en 3 min" >&2; exit 2; }
fi

secret() { head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24; }
for name in POSTGRES_ADMIN AUTH ORDERS INVENTORY PAYMENT DELIVERY REALTIME HIVE DASHBOARD; do
  export "${name}_DB_PASSWORD=$(secret)"
done
export POSTGRES_ADMIN_PASSWORD="$POSTGRES_ADMIN_DB_PASSWORD"

docker network create "$network" >/dev/null || exit 2
init_dir="$(cd "$root/infra/postgres/init" && (pwd -W 2>/dev/null || pwd))"
MSYS_NO_PATHCONV=1 docker run -d --name "$container" --network "$network" --memory 400m \
  -p 127.0.0.1::5432 \
  -e POSTGRES_USER=postgres -e POSTGRES_DB=market -e POSTGRES_PASSWORD="$POSTGRES_ADMIN_PASSWORD" \
  -e AUTH_DB_PASSWORD -e ORDERS_DB_PASSWORD -e INVENTORY_DB_PASSWORD -e PAYMENT_DB_PASSWORD \
  -e DELIVERY_DB_PASSWORD -e REALTIME_DB_PASSWORD -e HIVE_DB_PASSWORD -e DASHBOARD_DB_PASSWORD \
  -v "$init_dir:/docker-entrypoint-initdb.d:ro" postgres:16.8-alpine >/dev/null || exit 2

ready=0
for _ in $(seq 1 60); do
  if docker logs "$container" 2>&1 | grep -q "init process complete" \
     && docker exec "$container" pg_isready -U postgres -d market -h 127.0.0.1 >/dev/null 2>&1; then ready=1; break; fi
  sleep 2
done
[ "$ready" = 1 ] || { docker logs "$container" 2>&1 | tail -20; echo "PostgreSQL non prêt" >&2; exit 2; }

export PGHOST=127.0.0.1
export PGPORT="$(docker port "$container" 5432/tcp | head -1 | sed 's/.*://')"
export POSTGRES_HOST="$PGHOST" POSTGRES_PORT="$PGPORT"
# Variables exigées par les réglages du service auth (valeurs de test sans portée, jamais utilisées ici).
for name in JWT_ISSUER JWT_AUDIENCE; do export "$name=ec1-test"; done
export JWT_PRIVATE_KEY_PATH=/nonexistent JWT_PUBLIC_KEY_PATH=/nonexistent
for name in CLIENT SELLER OPS ADMIN CATALOG_MANAGER ANALYST LOGISTICS CUSTOMER; do
  export "DEMO_${name}_PASSWORD=$(secret)"
done

err="$(mktemp)"
cd "$root" || exit 2
status=0
echo "=== Image : $(docker exec "$container" postgres --version) ; mémoire $(docker inspect -f '{{.HostConfig.Memory}}' "$container") octets"
echo "=== Initialisation : rôles créés par infra/postgres/init"
docker exec "$container" psql -U postgres -d market -Atc \
  "SELECT rolname FROM pg_roles WHERE rolname LIKE '%\_svc' ORDER BY 1" | paste -sd' ' -

echo "=== Migrations alembic (rôle de chaque service)"
for service in auth order inventory payment delivery; do
  if uv run --frozen alembic -c "services/$service/alembic.ini" upgrade head >/dev/null 2>"$err"; then
    echo "  $service : upgrade head OK"
  else
    echo "  $service : ECHEC"; tail -5 "$err"; status=1
  fi
done
rm -f "$err"
docker exec "$container" psql -U postgres -d market -Atc \
  "SELECT table_schema, count(*) FROM information_schema.tables WHERE table_schema IN ('auth','orders','inventory','payment','delivery','realtime') GROUP BY 1 ORDER BY 1" | paste -sd' ' -

if [ "${EC1_NEGATIVE:-0}" = 1 ]; then
  echo "=== Contrôle négatif : droits en trop ajoutés par l'administrateur"
  docker exec -i "$container" psql -v ON_ERROR_STOP=1 -U postgres -d market <<'SQL'
GRANT USAGE ON SCHEMA orders TO payment_svc;
GRANT SELECT ON delivery.hubs TO realtime_svc;
GRANT SELECT (occupied) ON delivery.hub_occupancy TO realtime_svc;
GRANT SELECT ON realtime.ingested_events TO dashboard_svc;
ALTER TABLE inventory.stock DROP CONSTRAINT stock_available_nonnegative;
SQL
  detected=0
  if ! docker exec -i "$container" psql -v ON_ERROR_STOP=1 -U postgres -d market \
       < "$root/infra/postgres/tests/check-isolation.sql" 2>&1; then detected=$((detected + 1)); fi
  echo "--- check-isolation.sql terminé (voir l'erreur ci-dessus)"
  uv run --frozen python infra/postgres/tests/check_access.py; access=$?
  [ "$access" = 1 ] && detected=$((detected + 1))
  echo "=== Contrôle négatif : $detected détection(s) sur 2 attendues (check-isolation.sql, check_access.py)"
  [ "$detected" = 2 ] && exit 0
  exit 1
fi

echo "=== check-isolation.sql (catalogue)"
if docker exec -i "$container" psql -v ON_ERROR_STOP=1 -U postgres -d market < "$root/infra/postgres/tests/check-isolation.sql"; then
  echo "  check-isolation.sql : OK"
else
  echo "  check-isolation.sql : ECHEC"; status=1
fi

echo "=== check_access.py (connexions réelles)"
uv run --frozen python infra/postgres/tests/check_access.py || status=1

echo "=== charge_auto_assign.py"
uv run --frozen python infra/postgres/tests/charge_auto_assign.py || status=1

exit "$status"
