#!/bin/sh
# Matrice de droits du lac sur un MinIO jetable construit avec l'image et le provisionnement de Market.
# Identifiants aléatoires, propres à l'essai ; la pile de démonstration n'est ni lue ni modifiée.
set -u
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")"
N=bench-minio-lac
rnd() { head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c "$1"; }
ROOT_U=root$(rnd 6); ROOT_P=$(rnd 20); SVC_U=svc$(rnd 6); SVC_P=$(rnd 20)
CON_U=consult$(rnd 4); CON_P=$(rnd 20); ING_U=ingest$(rnd 4); ING_P=$(rnd 20)
docker rm -f $N >/dev/null 2>&1
docker run -d --name $N --network market_default --memory 512m \
  -e ENVIRONMENT=local -e MINIO_ROOT_USER=$ROOT_U -e MINIO_ROOT_PASSWORD=$ROOT_P \
  -e MINIO_SERVICE_USER=$SVC_U -e MINIO_SERVICE_PASSWORD=$SVC_P \
  -v "$(pwd -W 2>/dev/null || pwd)/politique_consultation.json:/tmp/consult.json:ro" \
  -v "$(pwd -W 2>/dev/null || pwd)/politique_ingestion.json:/tmp/ingest.json:ro" \
  market-minio:latest >/dev/null
for i in $(seq 1 40); do docker exec $N test -f /tmp/market-minio-ready 2>/dev/null && break; sleep 1; done
mc() { docker exec "$N" mc --config-dir /tmp/mc --no-color "$@"; }
mc alias set root http://127.0.0.1:9000 $ROOT_U $ROOT_P >/dev/null
mc admin policy create root consultation /tmp/consult.json >/dev/null
mc admin policy create root ingestion /tmp/ingest.json >/dev/null
mc admin user add root $CON_U $CON_P >/dev/null; mc admin policy attach root consultation --user $CON_U >/dev/null
mc admin user add root $ING_U $ING_P >/dev/null; mc admin policy attach root ingestion --user $ING_U >/dev/null
echo "contenu brut d'essai" | docker exec -i $N sh -c 'cat > /tmp/o.txt'
mc cp /tmp/o.txt root/raw/commande_brute.txt >/dev/null
mc cp /tmp/o.txt root/consumption/hub_daily_stats.txt >/dev/null
mc alias set svc http://127.0.0.1:9000 $SVC_U $SVC_P >/dev/null
mc alias set con http://127.0.0.1:9000 $CON_U $CON_P >/dev/null
mc alias set ing http://127.0.0.1:9000 $ING_U $ING_P >/dev/null
res() { if "$@" >/dev/null 2>&1; then echo "autorisé"; else echo "REFUSÉ"; fi; }
anon() { # lecture anonyme HTTP
  c=$(docker exec $N wget -q -S -O /dev/null "http://127.0.0.1:9000/$1" 2>&1 | head -1 | grep -o "[0-9][0-9][0-9]" | head -1); echo "HTTP ${c:-?}"; }
printf '| Identité | Lister raw | Lire raw | Écrire raw | Lire consumption | Écrire consumption | Supprimer consumption |\n|---|---|---|---|---|---|---|\n'
for id in svc ing con; do
  case $id in svc) lib="Compte de service actuel (politique versionnée)";; ing) lib="Ingestion (proposition)";; con) lib="Consultation (proposition)";; esac
  printf '| %s | %s | %s | %s | %s | %s | %s |\n' "$lib" \
   "$(res mc ls $id/raw)" "$(res mc cat $id/raw/commande_brute.txt)" "$(res mc cp /tmp/o.txt $id/raw/ecriture_$id.txt)" \
   "$(res mc cat $id/consumption/hub_daily_stats.txt)" "$(res mc cp /tmp/o.txt $id/consumption/ecriture_$id.txt)" "$(res mc rm $id/consumption/hub_daily_stats.txt)"
  mc cp /tmp/o.txt root/consumption/hub_daily_stats.txt >/dev/null  # rétablit l'objet avant l'identité suivante
done
echo; echo "Lecture anonyme : raw -> $(anon raw/commande_brute.txt) ; consumption -> $(anon consumption/hub_daily_stats.txt)"
mc admin user info root $SVC_U | grep -i "PolicyName"
docker rm -f $N >/dev/null
