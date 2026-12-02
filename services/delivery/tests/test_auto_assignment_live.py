"""Régression SQL réelle : exiger une pile jetable et delivery publié en boucle locale."""
import os
import selectors
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
import pytest

pytestmark = pytest.mark.live


def test_concurrent_creations_wait_for_a_locked_hub_with_spare_places():
    url = os.environ.get("DELIVERY_TEST_URL")
    project = os.environ.get("COMPOSE_PROJECT_NAME")
    if not url or not project:
        pytest.fail("DELIVERY_TEST_URL et COMPOSE_PROJECT_NAME sont exigés pour cet essai live")
    command = ["docker", "compose", "-p", project, "exec", "-T", "postgres", "psql",
               "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "market"]

    def sql(statement):
        return subprocess.run(command, input=statement, text=True, capture_output=True,  # noqa: S603 — commande fixe sans shell
                              check=True, timeout=20).stdout.strip()

    token = str(uuid4())
    hub = "LOCK-" + token
    previous = sql("SELECT COALESCE(jsonb_agg(hub_id), '[]'::jsonb) FROM delivery.hubs WHERE assignable;")
    command.extend(["-v", "test_hub=" + hub, "-v", "test_token=" + token, "-v", "restore=" + previous])
    sql("""BEGIN; UPDATE delivery.hubs SET assignable=false;
        INSERT INTO delivery.hubs (hub_id,name,kind) VALUES (:'test_hub','test verrou','LOCAL');
        INSERT INTO delivery.hub_occupancy (hub_id,capacity,occupied) VALUES (:'test_hub',20,0); COMMIT;""")
    lock = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,  # noqa: S603
                            text=True, bufsize=1)
    try:
        lock.stdin.write("BEGIN; SELECT hub_id FROM delivery.hub_occupancy WHERE hub_id=:'test_hub' FOR UPDATE;\n")
        lock.stdin.flush()
        with selectors.DefaultSelector() as ready:
            ready.register(lock.stdout, selectors.EVENT_READ)
            assert ready.select(10), "Le verrou PostgreSQL n'a pas été obtenu"
            assert lock.stdout.readline().strip() == hub

        def create(index):
            response = httpx.post(url + "/v1/shipments", timeout=20,
                                  json={"order_id": f"{token}-{index}", "customer_id": "lock-test",
                                        "lines": [{"sku": "lock-test", "quantity": 1, "seller_id": "seller-test"}]})
            assert response.status_code == 201, response.text
            return response.json()[0]

        with ThreadPoolExecutor(max_workers=10) as pool:
            requests = [pool.submit(create, i) for i in range(10)]
            # Attendre la preuve côté PostgreSQL que toutes les requêtes ont atteint le verrou
            # (ou ont déjà fini avec SKIP LOCKED), pas une durée arbitraire de synchronisation.
            deadline = time.monotonic() + 10
            while True:
                blocked = int(sql("SELECT count(*) FROM pg_stat_activity WHERE usename='delivery_svc' "
                                  "AND wait_event_type='Lock' AND query LIKE '%UPDATE delivery.hub_occupancy AS o%';"))
                if blocked + sum(request.done() for request in requests) >= 10:
                    break
                assert time.monotonic() < deadline, "Les créations n'ont pas toutes atteint l'affectation"
                time.sleep(.05)
            lock.stdin.write("COMMIT;\n\\q\n")
            lock.stdin.flush()
            lock.wait(timeout=10)
            results = [request.result() for request in requests]
        assert len({row["id"] for row in results}) == 10
        assert [row["hub_id"] for row in results] == [hub] * 10
        assert sql("SELECT occupied FROM delivery.hub_occupancy WHERE hub_id=:'test_hub';") == "10"
    finally:
        if lock.poll() is None:
            lock.communicate("ROLLBACK;\n\\q\n", timeout=10)
        sql("""BEGIN;
            DELETE FROM delivery.shipment_events WHERE shipment_id IN
                (SELECT id FROM delivery.shipments WHERE customer_id='lock-test'
                    AND order_id LIKE (:'test_token' || '-%'));
            DELETE FROM delivery.shipment_items WHERE shipment_id IN
                (SELECT id FROM delivery.shipments WHERE customer_id='lock-test'
                    AND order_id LIKE (:'test_token' || '-%'));
            DELETE FROM delivery.shipments WHERE customer_id='lock-test'
                    AND order_id LIKE (:'test_token' || '-%');
            DELETE FROM delivery.hub_occupancy WHERE hub_id=:'test_hub';
            DELETE FROM delivery.hubs WHERE hub_id=:'test_hub';
            UPDATE delivery.hubs SET assignable=true
                WHERE hub_id IN (SELECT jsonb_array_elements_text(:'restore'::jsonb)); COMMIT;""")
