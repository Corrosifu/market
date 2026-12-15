#!/bin/sh
set -eu

docker compose exec -T auth python -m market_auth.seed
docker compose exec -T catalog python -m market_catalog.seed
docker compose exec -T inventory python -m market_inventory.seed
docker compose exec -T delivery python -m market_delivery.seed

docker compose exec -T postgres psql --no-psqlrc --username postgres --dbname market \
    --set ON_ERROR_STOP=1 <<'SQL'
DO $$
BEGIN
    IF to_regclass('realtime.hub_presence') IS NULL
        OR to_regclass('realtime.hub_occupancy_window') IS NULL
        OR to_regclass('realtime.hub_alert_state') IS NULL THEN
        RAISE EXCEPTION 'Tables realtime manquantes. Exécutez docker compose down -v, puis recréez la pile avant de relancer le seed.';
    END IF;

    UPDATE realtime.hub_presence SET present = 0 WHERE hub_id = 'HUB-TEST-10' OR hub_id LIKE 'HUB-LOC-%';
    DELETE FROM realtime.hub_occupancy_window WHERE hub_id = 'HUB-TEST-10' OR hub_id LIKE 'HUB-LOC-%';
    UPDATE realtime.hub_alert_state SET saturated = false WHERE hub_id = 'HUB-TEST-10' OR hub_id LIKE 'HUB-LOC-%';
END;
$$;
SQL
