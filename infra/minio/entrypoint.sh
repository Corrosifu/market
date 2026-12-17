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

# Comptes par rôle (moindre privilège) : facultatifs. Aucune variable définie, aucun compte créé.
# Un identifiant sans mot de passe (ou l'inverse), un doublon ou un mot de passe d'exemple hors local arrêtent le démarrage.
seen_users=" $MINIO_ROOT_USER $MINIO_SERVICE_USER "
seen_passwords=" $MINIO_ROOT_PASSWORD $MINIO_SERVICE_PASSWORD "
check_role() {
    role=$1 role_user=$2 role_password=$3
    [ -z "$role_user" ] && [ -z "$role_password" ] && return 0
    if [ -z "$role_user" ] || [ -z "$role_password" ]; then
        printf '%s\n' "Le compte MinIO « $role » exige un identifiant et un mot de passe." >&2
        exit 1
    fi
    case "$seen_users" in *" $role_user "*)
        printf '%s\n' "Le compte MinIO « $role » doit avoir un identifiant distinct des autres comptes." >&2
        exit 1 ;;
    esac
    case "$seen_passwords" in *" $role_password "*)
        printf '%s\n' "Le compte MinIO « $role » doit avoir un mot de passe distinct des autres comptes." >&2
        exit 1 ;;
    esac
    if [ "${ENVIRONMENT:-local}" != local ]; then
        case "$role_password" in change-me-*)
            printf '%s\n' "Définissez un mot de passe pour le compte MinIO « $role » hors environnement local." >&2
            exit 1 ;;
        esac
    fi
    seen_users="$seen_users$role_user "
    seen_passwords="$seen_passwords$role_password "
}
check_role ingestion "${MINIO_INGEST_USER:-}" "${MINIO_INGEST_PASSWORD:-}"
check_role traitement "${MINIO_PROCESS_USER:-}" "${MINIO_PROCESS_PASSWORD:-}"
check_role consultation "${MINIO_READ_USER:-}" "${MINIO_READ_PASSWORD:-}"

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

# Un compte par rôle, une politique par compte (infra/minio/policies/). Même démarche que le compte de service.
provision_role() {
    policy=$1 role_user=$2 role_password=$3
    [ -z "$role_user" ] && return 0
    admin_mc admin policy create bootstrap "market-$policy" "/etc/minio/policies/$policy.json"
    admin_mc admin user add bootstrap "$role_user" "$role_password"
    admin_mc admin policy attach bootstrap "market-$policy" --user "$role_user" || true
    if ! admin_mc admin user info bootstrap "$role_user" | grep -Eq "PolicyName:[[:space:]]*.*market-$policy"; then
        printf '%s\n' "La politique du compte MinIO « $policy » n'est pas attachée." >&2
        exit 1
    fi
}
provision_role ingestion "${MINIO_INGEST_USER:-}" "${MINIO_INGEST_PASSWORD:-}"
provision_role traitement "${MINIO_PROCESS_USER:-}" "${MINIO_PROCESS_PASSWORD:-}"
provision_role consultation "${MINIO_READ_USER:-}" "${MINIO_READ_PASSWORD:-}"

rm -rf "$config_dir"
touch "$ready"
wait "$minio_pid"
