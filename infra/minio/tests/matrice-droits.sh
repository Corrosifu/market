#!/usr/bin/env bash
# Matrice de droits MinIO (moindre privilège) rejouable, sur un MinIO jetable.
#
# - construit l'image locale sous un nom neuf (ec1-minio:test) à partir de infra/minio/Dockerfile ;
# - lance ec1-minio-matrice avec des identifiants aléatoires, propres à l'essai, sur un réseau dédié ec1-net ;
# - rejoue la matrice de droits et ÉCHOUE (code 1) si une cellule diffère de l'attendu codé ci-dessous ;
# - vérifie la rétrocompatibilité (sans variables de rôle, seul le compte de service existe) et les garde-fous ;
# - essai réel de compatibilité : Delta/Spark S3A avec l'identité « traitement », depuis l'image market-batch
#   (lue seulement, jamais modifiée).
#
# Ne lit ni n'écrit la pile de démonstration, ne lit pas .env, ne touche qu'aux objets Docker nommés ec1-*.
# Usage : [MINIO_BASE_IMAGE=market-minio:latest] bash infra/minio/tests/matrice-droits.sh [--sans-spark] [--sans-build]
# Prérequis : docker ; image market-batch:latest (sauf --sans-spark).
set -u
export MSYS_NO_PATHCONV=1

racine=$(cd "$(dirname "$0")/../../.." && pwd)
dossier_tests=$(cd "$(dirname "$0")" && (pwd -W 2>/dev/null || pwd))
IMAGE=ec1-minio:test
BATCH_IMAGE=${BATCH_IMAGE:-market-batch:latest}
RESEAU=ec1-net
MATRICE=ec1-minio-matrice
COMPAT=ec1-minio-compat
SPARK=ec1-spark-delta
GARDE=ec1-minio-garde

avec_spark=1
avec_build=1
for argument in "$@"; do
    case "$argument" in
        --sans-spark) avec_spark=0 ;;
        --sans-build) avec_build=0 ;;
        *) printf 'Argument inconnu : %s\n' "$argument" >&2; exit 2 ;;
    esac
done

echecs=0
echec() { echecs=$((echecs + 1)); printf 'ECHEC : %s\n' "$1" >&2; }

nettoyer() {
    docker rm -f "$MATRICE" "$COMPAT" "$SPARK" "$GARDE" >/dev/null 2>&1
    docker network rm "$RESEAU" >/dev/null 2>&1
}
trap nettoyer EXIT
nettoyer

alea() { head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c "$1"; }
ROOT_U=root$(alea 6); ROOT_P=$(alea 24)
SVC_U=svc$(alea 6); SVC_P=$(alea 24)
ING_U=ingest$(alea 4); ING_P=$(alea 24)
TRT_U=traite$(alea 4); TRT_P=$(alea 24)
CON_U=consult$(alea 4); CON_P=$(alea 24)

if [ "$avec_build" = 1 ] && [ -n "${MINIO_BASE_IMAGE:-}" ]; then
    # Variante légère : l'image existante (binaires déjà compilés) reçoit seulement le script et les politiques du dépôt.
    echo "== Couche $IMAGE sur $MINIO_BASE_IMAGE (script de démarrage et politiques du dépôt, sans recompiler MinIO)"
    printf 'FROM %s\nCOPY --chmod=755 infra/minio/entrypoint.sh /usr/local/bin/start-minio\nCOPY infra/minio/lakehouse-policy.json /etc/minio/lakehouse-policy.json\nCOPY infra/minio/policies/ /etc/minio/policies/\n' "$MINIO_BASE_IMAGE" \
        | (cd "$racine" && docker build -q -f - -t "$IMAGE" .) >/dev/null || { echo "Construction impossible." >&2; exit 1; }
elif [ "$avec_build" = 1 ]; then
    echo "== Construction de $IMAGE"
    (cd "$racine" && docker build -q -f infra/minio/Dockerfile -t "$IMAGE" .) >/dev/null || { echo "Construction impossible." >&2; exit 1; }
fi
docker image inspect "$IMAGE" >/dev/null 2>&1 || { echo "Image $IMAGE absente." >&2; exit 1; }
docker network create "$RESEAU" >/dev/null || { echo "Réseau $RESEAU impossible à créer." >&2; exit 1; }

attendre_pret() { # conteneur
    for _ in $(seq 1 90); do
        docker exec "$1" test -f /tmp/market-minio-ready 2>/dev/null && return 0
        docker ps -q -f "name=^$1\$" | grep -q . || return 1
        sleep 1
    done
    return 1
}

# --- 1. Matrice de droits -------------------------------------------------------------------------
echo "== Démarrage de $MATRICE (comptes : service, ingestion, traitement, consultation)"
docker run -d --name "$MATRICE" --network "$RESEAU" --memory 512m \
    -e ENVIRONMENT=local -e MINIO_ROOT_USER="$ROOT_U" -e MINIO_ROOT_PASSWORD="$ROOT_P" \
    -e MINIO_SERVICE_USER="$SVC_U" -e MINIO_SERVICE_PASSWORD="$SVC_P" \
    -e MINIO_INGEST_USER="$ING_U" -e MINIO_INGEST_PASSWORD="$ING_P" \
    -e MINIO_PROCESS_USER="$TRT_U" -e MINIO_PROCESS_PASSWORD="$TRT_P" \
    -e MINIO_READ_USER="$CON_U" -e MINIO_READ_PASSWORD="$CON_P" \
    "$IMAGE" >/dev/null || { echo "Démarrage impossible." >&2; exit 1; }
attendre_pret "$MATRICE" || { echo "MinIO n'est pas prêt." >&2; docker logs "$MATRICE" 2>&1 | tail -5 >&2; exit 1; }

mc() { docker exec "$MATRICE" mc --config-dir /tmp/mc --no-color "$@"; }
mc alias set root http://127.0.0.1:9000 "$ROOT_U" "$ROOT_P" >/dev/null
mc alias set svc http://127.0.0.1:9000 "$SVC_U" "$SVC_P" >/dev/null
mc alias set ing http://127.0.0.1:9000 "$ING_U" "$ING_P" >/dev/null
mc alias set trt http://127.0.0.1:9000 "$TRT_U" "$TRT_P" >/dev/null
mc alias set con http://127.0.0.1:9000 "$CON_U" "$CON_P" >/dev/null
echo "contenu d'essai" | docker exec -i "$MATRICE" sh -c 'cat > /tmp/o.txt'
poser() { mc cp /tmp/o.txt "root/raw/commande_brute.txt" >/dev/null && mc cp /tmp/o.txt "root/consumption/hub_daily_stats.txt" >/dev/null; }
poser || { echo "Dépôt des objets d'essai impossible." >&2; exit 1; }

# A = autorisé, R = refusé (« Access Denied » ou « Insufficient permissions » selon la commande mc), E = autre erreur (toujours une anomalie).
cellule() {
    sortie=$(mc "$@" 2>&1) && { printf A; return; }
    if printf '%s' "$sortie" | grep -qiE 'access denied|insufficient permissions'; then printf R; else printf E; printf '%s\n' "$*" "$sortie" >> "${ERREURS_FICHIER:-/dev/null}"; fi
}
libelle() { case "$1" in A) printf 'autorisé';; R) printf 'REFUSÉ';; *) printf 'ERREUR';; esac; }

# Attendu, dans l'ordre des colonnes : lister raw, lire raw, écrire raw, supprimer raw, écrire staging,
# lire consumption, écrire consumption, supprimer consumption.
attendu() {
    case "$1" in
        svc) echo AAAAAAAA ;; # compte historique : tout sur les quatre zones
        ing) echo AAARRRRR ;; # ingestion : raw en lecture/écriture, sans suppression, rien d'autre
        trt) echo AARRAAAA ;; # traitement : raw en lecture ; staging/curated/consumption en lecture/écriture/suppression
        con) echo RRRRRARR ;; # consultation : consumption en lecture seule
    esac
}

echo
echo '== Matrice (résultat réel ; « ≠ attendu » marque une cellule qui diffère de l attendu)'
echo '| Identité | Lister raw | Lire raw | Écrire raw | Supprimer raw | Écrire staging | Lire consumption | Écrire consumption | Supprimer consumption |'
echo '|---|---|---|---|---|---|---|---|---|'
for id in svc ing trt con; do
    case $id in
        svc) nom='Compte de service historique' ;;
        ing) nom='Ingestion' ;;
        trt) nom='Traitement (Spark batch)' ;;
        con) nom='Consultation' ;;
    esac
    obtenu=$(
        cellule ls "$id/raw"
        cellule cat "$id/raw/commande_brute.txt"
        cellule cp /tmp/o.txt "$id/raw/ecriture_$id.txt"
        cellule rm "$id/raw/commande_brute.txt"
        cellule cp /tmp/o.txt "$id/staging/ecriture_$id.txt"
        cellule cat "$id/consumption/hub_daily_stats.txt"
        cellule cp /tmp/o.txt "$id/consumption/ecriture_$id.txt"
        cellule rm "$id/consumption/hub_daily_stats.txt"
    )
    poser >/dev/null || echec "rétablissement des objets d'essai après $id"
    voulu=$(attendu "$id")
    ligne="| $nom |"
    for i in 0 1 2 3 4 5 6 7; do
        o=${obtenu:$i:1}; v=${voulu:$i:1}
        if [ "$o" = "$v" ]; then ligne="$ligne $(libelle "$o") |"; else ligne="$ligne $(libelle "$o") (≠ attendu : $(libelle "$v")) |"; fi
    done
    echo "$ligne"
    [ "$obtenu" = "$voulu" ] || echec "matrice, ligne « $nom » : obtenu $obtenu, attendu $voulu"
done

anonyme() { # code HTTP d'une lecture sans identifiants
    code=$(docker exec "$MATRICE" wget -q -S -O /dev/null "http://127.0.0.1:9000/$1" 2>&1 | head -1 | grep -o '[0-9][0-9][0-9]' | head -1)
    printf '%s' "${code:-?}"
}
raw_anonyme=$(anonyme raw/commande_brute.txt); cons_anonyme=$(anonyme consumption/hub_daily_stats.txt)
echo
echo "Lecture anonyme : raw -> HTTP $raw_anonyme ; consumption -> HTTP $cons_anonyme (attendu : 403 et 403)"
[ "$raw_anonyme" = 403 ] && [ "$cons_anonyme" = 403 ] || echec "lecture anonyme : raw $raw_anonyme, consumption $cons_anonyme (attendu 403)"
echo "Politiques attachées :"
for u in "$SVC_U:market-lakehouse" "$ING_U:market-ingestion" "$TRT_U:market-traitement" "$CON_U:market-consultation"; do
    politique=$(mc admin user info root "${u%%:*}" | grep -i 'PolicyName' | tr -d '\r')
    echo "  ${u#*:} -> $politique"
    printf '%s' "$politique" | grep -q "${u#*:}" || echec "politique attendue ${u#*:} absente"
done

# --- 2. Rétrocompatibilité et garde-fous ------------------------------------------------------------
echo
echo "== Rétrocompatibilité : démarrage avec le seul compte de service (aucune variable de rôle)"
docker run -d --name "$COMPAT" --network "$RESEAU" --memory 512m \
    -e ENVIRONMENT=local -e MINIO_ROOT_USER="$ROOT_U" -e MINIO_ROOT_PASSWORD="$ROOT_P" \
    -e MINIO_SERVICE_USER="$SVC_U" -e MINIO_SERVICE_PASSWORD="$SVC_P" "$IMAGE" >/dev/null
if attendre_pret "$COMPAT"; then
    docker exec "$COMPAT" mc --config-dir /tmp/mc --no-color alias set root http://127.0.0.1:9000 "$ROOT_U" "$ROOT_P" >/dev/null
    utilisateurs=$(docker exec "$COMPAT" mc --config-dir /tmp/mc --no-color admin user list root | grep -c .)
    echo "Comptes MinIO créés : $utilisateurs (attendu : 1, le compte de service)"
    [ "$utilisateurs" = 1 ] || echec "rétrocompatibilité : $utilisateurs comptes au lieu de 1"
else
    echec "rétrocompatibilité : MinIO ne démarre pas avec le seul compte de service"
fi
docker rm -f "$COMPAT" >/dev/null 2>&1

garde_fou() { # description, code attendu non nul, variables -e...
    description=$1; shift
    sortie=$(timeout 90 docker run --rm --name "$GARDE" --memory 512m \
        -e MINIO_ROOT_USER="$ROOT_U" -e MINIO_ROOT_PASSWORD="$ROOT_P" \
        -e MINIO_SERVICE_USER="$SVC_U" -e MINIO_SERVICE_PASSWORD="$SVC_P" "$@" "$IMAGE" 2>&1)
    code=$?
    echo "Garde-fou « $description » : code de sortie $code ; message : $(printf '%s' "$sortie" | tail -1)"
    [ "$code" = 1 ] || echec "garde-fou « $description » : code $code au lieu de 1"
}
echo "== Garde-fous (le démarrage doit être refusé, code 1)"
garde_fou "identifiant sans mot de passe" -e MINIO_INGEST_USER=ingest-seul
garde_fou "mot de passe d'exemple hors local" -e ENVIRONMENT=production -e MINIO_INGEST_USER=ingest-x -e MINIO_INGEST_PASSWORD=change-me-ingest-local
garde_fou "mot de passe identique au compte racine" -e MINIO_READ_USER=lecture-x -e MINIO_READ_PASSWORD="$ROOT_P"
garde_fou "identifiant identique entre deux rôles" -e MINIO_INGEST_USER=meme -e MINIO_INGEST_PASSWORD="$ING_P" -e MINIO_PROCESS_USER=meme -e MINIO_PROCESS_PASSWORD="$TRT_P"

# --- 3. Essai réel Delta / Spark S3A -------------------------------------------------------------------
spark_run() { # identifiant, mot de passe, préfixe -> lignes ETAPE|...
    docker run --rm --name "$SPARK" --network "$RESEAU" --memory 2000m --read-only \
        --tmpfs /tmp:rw,exec,mode=1777,size=700m -w /tmp -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 \
        -e AWS_ACCESS_KEY_ID="$1" -e AWS_SECRET_ACCESS_KEY="$2" -e S3_ENDPOINT="http://$MATRICE:9000" \
        -v "$dossier_tests:/ec1:ro" "$BATCH_IMAGE" python /ec1/delta_compat.py "$3" 2>"${SPARK_STDERR:-/dev/null}" | grep '^ETAPE|'
}
verifier_spark() { # sortie ; attendu OK partout sauf « écrire raw refusé » (ECHEC avec refus)
    while IFS='|' read -r _ nom statut cause; do
        if [ "$nom" = 'écrire raw refusé' ]; then
            if [ "$statut" = ECHEC ] && printf '%s' "$cause" | grep -qi 'denied\|403\|forbidden'; then ok=1; else ok=0; fi
        else
            [ "$statut" = OK ] && ok=1 || ok=0
        fi
        [ "$ok" = 1 ] || echec "Spark, étape « $nom » : $statut $cause"
    done <<EOF
$1
EOF
}
if [ "$avec_spark" = 1 ]; then
    docker image inspect "$BATCH_IMAGE" >/dev/null 2>&1 || { echo "Image $BATCH_IMAGE absente." >&2; exit 1; }
    echo
    echo "== Essai réel Delta/Spark S3A avec l'identité « traitement » (image $BATCH_IMAGE en lecture seule)"
    sortie=$(spark_run "$TRT_U" "$TRT_P" essai-traitement)
    printf '%s\n' "$sortie"
    [ -n "$sortie" ] || echec "Spark : aucune sortie (démarrage impossible ?)"
    verifier_spark "$sortie"

    echo
    echo "== Contrôle négatif : même politique SANS s3:DeleteObject (informatif, ne fait pas échouer le script)"
    sed '/s3:DeleteObject/d' "$racine/infra/minio/policies/traitement.json" | docker exec -i "$MATRICE" sh -c 'cat > /tmp/sans-delete.json'
    NSD_U=nodel$(alea 4); NSD_P=$(alea 24)
    mc admin policy create root traitement-sans-delete /tmp/sans-delete.json >/dev/null
    mc admin user add root "$NSD_U" "$NSD_P" >/dev/null
    mc admin policy attach root traitement-sans-delete --user "$NSD_U" >/dev/null
    spark_run "$NSD_U" "$NSD_P" essai-sans-delete
fi

echo
if [ "$echecs" -gt 0 ]; then
    printf 'RÉSULTAT : %s écart(s) avec l attendu.\n' "$echecs"
    exit 1
fi
echo 'RÉSULTAT : toutes les cellules correspondent à l attendu.'
