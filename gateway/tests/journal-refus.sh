#!/usr/bin/env bash
# Preuve : la passerelle NGINX journalise chaque 401 et 403 en JSON (format « refus »),
# sans jamais écrire le jeton ni le mot de passe.
#
# Environnement jetable : réseau ec1-gw-net, conteneurs ec1-fake-auth, ec1-fake-upstream et
# ec1-gw-gateway (mémoire 256m chacun). La vraie configuration gateway/nginx/ est copiée
# telle quelle dans le conteneur ; les noms d'hôtes amont (auth, catalog, order, ...) sont
# résolus par des alias de réseau, donc aucune modification de la configuration.
# Tout est supprimé à la sortie, même en cas d'échec. Idempotent : les restes d'une exécution
# interrompue sont retirés au démarrage.
#
# Variables : GATEWAY_IMAGE (défaut market-gateway:latest, image déjà construite par compose),
#             PYTHON_IMAGE (défaut python:3.12-slim-bookworm), GATEWAY_TEST_LOCK (verrou partagé
#             avec les autres essais Docker ; défaut ${TMPDIR:-/tmp}/ec1-docker.lock),
#             GATEWAY_CONF_DIR (configuration à éprouver ; défaut gateway/nginx, utile pour
#             vérifier que le test échoue sur une configuration volontairement cassée).
set -u
export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*'

ICI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RACINE="$(cd "$ICI/../.." && pwd)"
GATEWAY_IMAGE="${GATEWAY_IMAGE:-market-gateway:latest}"
PYTHON_IMAGE="${PYTHON_IMAGE:-python:3.12-slim-bookworm}"
CONF="${GATEWAY_CONF_DIR:-$RACINE/gateway/nginx}"
VERROU="${GATEWAY_TEST_LOCK:-${TMPDIR:-/tmp}/ec1-docker.lock}"
RESEAU=ec1-gw-net
AUTH=ec1-fake-auth
AMONT=ec1-fake-upstream
GW=ec1-gw-gateway

natif() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }
PY=python; command -v python >/dev/null 2>&1 || PY=python3

TRAVAIL="$(mktemp -d)"
VERROU_PRIS=0

nettoyer() {
  docker rm -f "$GW" "$AUTH" "$AMONT" >/dev/null 2>&1
  docker network rm "$RESEAU" >/dev/null 2>&1
  rm -rf "$TRAVAIL"
  if [ "$VERROU_PRIS" = 1 ]; then rmdir "$VERROU" 2>/dev/null; fi
}
trap nettoyer EXIT
trap 'exit 130' INT TERM

echo "== Verrou Docker ($VERROU)"
for _ in $(seq 1 90); do
  if mkdir "$VERROU" 2>/dev/null; then VERROU_PRIS=1; break; fi
  sleep 2
done
[ "$VERROU_PRIS" = 1 ] || { echo "ECHEC : verrou non obtenu en 3 minutes"; exit 2; }

for image in "$GATEWAY_IMAGE" "$PYTHON_IMAGE"; do
  docker image inspect "$image" >/dev/null 2>&1 || { echo "ECHEC : image locale absente : $image"; exit 2; }
done

# Restes d'une exécution interrompue (seulement nos propres noms ec1-*).
docker rm -f "$GW" "$AUTH" "$AMONT" >/dev/null 2>&1
docker network rm "$RESEAU" >/dev/null 2>&1

echo "== Environnement jetable"
docker network create "$RESEAU" >/dev/null || exit 2
docker create --name "$AUTH" --network "$RESEAU" --network-alias auth -m 256m --cap-drop ALL \
  --security-opt no-new-privileges:true "$PYTHON_IMAGE" python -u /tmp/fake_services.py auth >/dev/null || exit 2
docker create --name "$AMONT" --network "$RESEAU" -m 256m --cap-drop ALL \
  --network-alias catalog --network-alias order --network-alias inventory --network-alias delivery \
  --network-alias dashboard_api --network-alias minio \
  --security-opt no-new-privileges:true "$PYTHON_IMAGE" python -u /tmp/fake_services.py upstream >/dev/null || exit 2
for conteneur in "$AUTH" "$AMONT"; do
  docker cp "$(natif "$ICI/fake_services.py")" "$conteneur:/tmp/fake_services.py" || exit 2
done
docker create --name "$GW" --network "$RESEAU" -m 256m -p 127.0.0.1::80 \
  --cap-drop ALL --cap-add CHOWN --cap-add SETUID --cap-add SETGID \
  --security-opt no-new-privileges:true "$GATEWAY_IMAGE" >/dev/null || exit 2
docker cp "$(natif "$CONF")/." "$GW:/etc/nginx/conf.d/" || exit 2
docker start "$AUTH" "$AMONT" "$GW" >/dev/null || exit 2

PORT="$(docker port "$GW" 80/tcp | head -n1 | sed 's/.*://')"
URL="http://127.0.0.1:$PORT"
pret=0
for _ in $(seq 1 30); do
  if [ "$(curl -s -o /dev/null -w '%{http_code}' "$URL/healthz")" = 200 ] \
     && [ "$(curl -s -o /dev/null -w '%{http_code}' -H 'Authorization: Bearer valide-client' "$URL/v1/orders/attente")" = 200 ]; then
    pret=1; break
  fi
  sleep 1
done
[ "$pret" = 1 ] || { echo "ECHEC : l'environnement ne répond pas"; docker logs "$GW" 2>&1 | tail -n 20; exit 2; }

# Valeurs qui ne doivent jamais figurer dans le journal.
JETON_INVALIDE="invalide-$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')"
MOT_DE_PASSE="mdp-$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')"
export SECRETS_A_ABSENT="$JETON_INVALIDE
$MOT_DE_PASSE
valide-client
valide-admin"

# Journal examiné : uniquement ce qui suit cette marque (les requêtes d'attente sont exclues).
AVANT="$(docker logs "$GW" 2>&1 | wc -l)"

CLIENT=00000000-0000-4000-8000-0000000000c1
CAS="$TRAVAIL/cas.tsv"
: > "$CAS"
# requete METHODE CHEMIN ATTENDU UID ROLE [curl...] ; UID/ROLE = « - » quand aucun refus identifié.
requete() {
  local methode="$1" chemin="$2" attendu="$3" uid="$4" role="$5"; shift 5
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' -X "$methode" "$@" "$URL$chemin")"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$methode" "$chemin" "$code" "$attendu" "$uid" "$role" >> "$CAS"
  echo "  $methode $chemin -> $code (attendu $attendu)"
}

echo "== Refus attendus dans le journal"
requete GET  /v1/orders/sans-jeton            401 - -
requete GET  /v1/orders/jeton-invalide        401 - - -H "Authorization: Bearer $JETON_INVALIDE"
requete GET  /v1/catalog/products/jeton-invalide 401 - - -H "Authorization: Bearer $JETON_INVALIDE"
requete POST /v1/catalog/products             401 - - -H 'Content-Type: application/json' -d '{}'
requete GET  /v1/auth/users                   403 "$CLIENT" client -H 'Authorization: Bearer valide-client'
requete POST /v1/auth/roles                   403 "$CLIENT" client -H 'Authorization: Bearer valide-client' \
  -H 'Content-Type: application/json' -d '{"email":"a@b.c","role":"admin"}'
requete POST /v1/auth/login                   401 - - -H 'Content-Type: application/json' \
  -d "{\"email\":\"a@b.c\",\"password\":\"$MOT_DE_PASSE\"}"
echo "== Témoins : aucune ligne de refus attendue"
requete GET  /v1/catalog/products             200 - -
requete GET  /v1/orders/autorise              200 - - -H 'Authorization: Bearer valide-client'

docker logs "$GW" 2>&1 | tail -n +$((AVANT + 1)) > "$TRAVAIL/journal.txt"
echo "== Lignes JSON du journal"
grep '^{"time"' "$TRAVAIL/journal.txt" | sed 's/^/  /'
echo "== Vérification"
"$PY" -I "$(natif "$ICI/verifier_journal.py")" "$(natif "$TRAVAIL/journal.txt")" "$(natif "$CAS")"
RESULTAT=$?
[ "$RESULTAT" = 0 ] || { echo "-- journal complet --"; sed 's/^/  /' "$TRAVAIL/journal.txt" | head -n 60; }
exit "$RESULTAT"
