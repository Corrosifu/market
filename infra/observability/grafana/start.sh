#!/bin/sh
set -eu

if [ "${ENVIRONMENT}" = local ]; then
    GF_SECURITY_ADMIN_PASSWORD=${GRAFANA_ADMIN_PASSWORD:-change-me-local}
else
    GF_SECURITY_ADMIN_PASSWORD=${GRAFANA_ADMIN_PASSWORD:?GRAFANA_ADMIN_PASSWORD est requis hors environnement local}
    if [ "$GF_SECURITY_ADMIN_PASSWORD" = change-me-local ]; then
        printf '%s\n' 'GRAFANA_ADMIN_PASSWORD ne peut pas valoir change-me-local hors environnement local' >&2
        exit 1
    fi
fi
export GF_SECURITY_ADMIN_PASSWORD

# Garder le provisioning utilisable avant l'arrivée des règles d'alerte.
GF_PATHS_PROVISIONING=$(mktemp -d)
for kind in alerting dashboards datasources plugins; do
    source_dir="/etc/market-grafana/provisioning/$kind"
    if [ -d "$source_dir" ]; then
        ln -s "$source_dir" "$GF_PATHS_PROVISIONING/$kind"
    else
        mkdir "$GF_PATHS_PROVISIONING/$kind"
    fi
done
export GF_PATHS_PROVISIONING

exec /run.sh
