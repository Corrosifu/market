#!/bin/sh
# Exécuter dans l'image Grafana, avec infra/observability montée dans /test.
set -eu

ln -s /test/grafana /etc/market-grafana
cat >/run.sh <<'EOF'
#!/bin/sh
set -eu
test "$GF_SECURITY_ADMIN_PASSWORD" = "$EXPECTED_PASSWORD"
test -r "$GF_PATHS_PROVISIONING/datasources/market.yaml"
test -r "$GF_PATHS_PROVISIONING/dashboards/market.yaml"
test -d "$GF_PATHS_PROVISIONING/alerting"
EOF
chmod +x /run.sh

ENVIRONMENT=local GRAFANA_ADMIN_PASSWORD= EXPECTED_PASSWORD=change-me-local \
    sh /etc/market-grafana/start.sh
echo 'Démarrage local avec le mot de passe de démonstration : OK'

ENVIRONMENT=staging GRAFANA_ADMIN_PASSWORD=jetable EXPECTED_PASSWORD=jetable \
    sh /etc/market-grafana/start.sh
echo 'Démarrage hors local avec le mot de passe fourni : OK'

if output=$(ENVIRONMENT=staging GRAFANA_ADMIN_PASSWORD= sh /etc/market-grafana/start.sh 2>&1); then
    echo 'Le démarrage hors local doit échouer sans mot de passe' >&2
    exit 1
fi
case "$output" in
    *"GRAFANA_ADMIN_PASSWORD est requis"*) ;;
    *) printf '%s\n' "$output" >&2; exit 1 ;;
esac
echo 'Refus de démarrer hors local sans mot de passe : OK'

if output=$(ENVIRONMENT=staging GRAFANA_ADMIN_PASSWORD=change-me-local \
    EXPECTED_PASSWORD=change-me-local sh /etc/market-grafana/start.sh 2>&1); then
    echo 'Le démarrage hors local doit refuser le mot de passe de démonstration' >&2
    exit 1
fi
case "$output" in
    *"GRAFANA_ADMIN_PASSWORD ne peut pas valoir change-me-local hors environnement local"*) ;;
    *) printf '%s\n' "$output" >&2; exit 1 ;;
esac
echo 'Refus du mot de passe de démonstration hors local : OK'
