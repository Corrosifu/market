#!/bin/sh
set -eu

: "${MINIO_ROOT_USER:?}" "${MINIO_ROOT_PASSWORD:?}" "${MINIO_SERVICE_USER:?}" "${MINIO_SERVICE_PASSWORD:?}"
if [ "$MINIO_SERVICE_USER" = "$MINIO_ROOT_USER" ] || [ "$MINIO_SERVICE_PASSWORD" = "$MINIO_ROOT_PASSWORD" ]; then
    printf '%s\n' 'Le compte de service MinIO doit avoir un identifiant et un mot de passe distincts du compte racine.' >&2
    exit 1
fi
if [ "${ENVIRONMENT:-local}" != local ] && [ "$MINIO_SERVICE_PASSWORD" = change-me-lakehouse-local ]; then
    printf '%s\n' 'Définissez MINIO_SERVICE_PASSWORD hors environnement local.' >&2
    exit 1
fi

ready=/tmp/market-minio-ready
rm -f "$ready"
config_dir=$(mktemp -d)

minio server /data --console-address :9001 "$@" &
minio_pid=$!
cleanup() {
    kill -TERM "$minio_pid" 2>/dev/null || true
    wait "$minio_pid" || true
    rm -rf "$config_dir"
    rm -f "$ready"
}
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

attempt=0
until wget -T 2 -q -O /dev/null http://127.0.0.1:9000/minio/health/cluster; do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 30 ] || ! kill -0 "$minio_pid" 2>/dev/null; then
        printf '%s\n' 'MinIO est indisponible pour le provisionnement du compte de service.' >&2
        exit 1
    fi
    sleep 1
done

# La configuration mc contient les identifiants racine pendant le provisionnement seulement.
admin_mc() {
    timeout 15 mc --config-dir "$config_dir" --no-color "$@"
}
if ! admin_mc alias set bootstrap http://127.0.0.1:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" --api S3v4 >/dev/null 2>&1; then
    printf '%s\n' 'Impossible de configurer la connexion administrative à MinIO.' >&2
    exit 1
fi
for bucket in raw staging curated consumption; do
    admin_mc mb --ignore-existing "bootstrap/$bucket"
done
admin_mc admin policy create bootstrap market-lakehouse /etc/minio/lakehouse-policy.json
# Le secret est passé en argument (forme documentée de mc) : il reste de toute façon dans l'environnement du conteneur.
admin_mc admin user add bootstrap "$MINIO_SERVICE_USER" "$MINIO_SERVICE_PASSWORD"
# Redémarrage sur un volume existant : la politique peut déjà être attachée (code de sortie non nul sans effet).
admin_mc admin policy attach bootstrap market-lakehouse --user "$MINIO_SERVICE_USER" || true
if ! admin_mc admin user info bootstrap "$MINIO_SERVICE_USER" | grep -Eq 'PolicyName:[[:space:]]*.*market-lakehouse'; then
    printf '%s\n' "La politique du compte de service MinIO n'est pas attachée." >&2
    exit 1
fi

rm -rf "$config_dir"
touch "$ready"
wait "$minio_pid"
