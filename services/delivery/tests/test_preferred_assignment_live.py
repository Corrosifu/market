"""Affectation préférée via l'API et PostgreSQL sur une pile jetable."""
import os
import subprocess
from uuid import uuid4

import httpx
import pytest

pytestmark = pytest.mark.live


def test_preferred_assignment_uses_open_hubs_in_order_without_taking_extra_places():
    url = os.environ.get("DELIVERY_TEST_URL")
    project = os.environ.get("COMPOSE_PROJECT_NAME")
    if not url or not project:
        pytest.fail("DELIVERY_TEST_URL et COMPOSE_PROJECT_NAME sont exigés pour cet essai live")

    prefix = f"PREFERRED-{uuid4()}-"
    command = [
        "docker", "compose", "-p", project, "exec", "-T", "postgres", "psql",
        "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-v", f"prefix={prefix}", "-U", "postgres", "-d", "market",
    ]

    def sql(statement):
        return subprocess.run(  # noqa: S603 — commande fixe sans shell
            command, input=statement, text=True, capture_output=True, check=True, timeout=20,
        ).stdout.strip()

    def assign(client, expected_suffix):
        response = client.post("/v1/hubs/assign", json={"preferred_hub": prefix + "P"})
        assert response.status_code == 200, response.text
        assert response.json() == {"hub_id": prefix + expected_suffix, "occupied": 1, "capacity": 1}

    def reservations():
        return sql("""SELECT hub_id, occupied, (
            SELECT count(*) FROM delivery.hub_manual_places AS places WHERE places.hub_id = occupancy.hub_id
        ) FROM delivery.hub_occupancy AS occupancy
        WHERE starts_with(hub_id, :'prefix') ORDER BY hub_id;""").splitlines()

    sql("""BEGIN;
        INSERT INTO delivery.hubs (hub_id, name, kind, assignable)
        SELECT :'prefix' || suffix, 'Test affectation', 'LOCAL', false
        FROM (VALUES ('P'), ('D'), ('C'), ('B'), ('A')) AS hubs(suffix);
        INSERT INTO delivery.hub_occupancy (hub_id, capacity, occupied, status)
        SELECT :'prefix' || suffix, 1, occupied, status FROM (VALUES
            ('P', 0, 'SATURATED'), ('D', 0, 'OPEN'), ('C', 0, 'OPEN'),
            ('B', 1, 'OPEN'), ('A', 0, 'SATURATED')
        ) AS hubs(suffix, occupied, status);
        INSERT INTO delivery.hub_links (hub_id, neighbour_hub_id)
        SELECT :'prefix' || 'P', :'prefix' || suffix
        FROM (VALUES ('D'), ('C'), ('B'), ('A')) AS neighbours(suffix);
        COMMIT;""")
    try:
        with httpx.Client(base_url=url, headers={"X-User-Id": "ops", "X-User-Role": "ops"}, timeout=20) as client:
            assign(client, "C")
            sql("""UPDATE delivery.hub_occupancy SET status = 'OPEN' WHERE hub_id = :'prefix' || 'P';""")
            assign(client, "P")
            assign(client, "D")
            before_conflict = reservations()
            assert before_conflict == [prefix + row for row in ("A|0|0", "B|1|0", "C|1|1", "D|1|1", "P|1|1")]

            response = client.post("/v1/hubs/assign", json={"preferred_hub": prefix + "P"})
            assert response.status_code == 409, response.text
            assert reservations() == before_conflict
    finally:
        sql("""BEGIN;
            DELETE FROM delivery.hub_manual_places WHERE starts_with(hub_id, :'prefix');
            DELETE FROM delivery.hub_links WHERE hub_id = :'prefix' || 'P';
            DELETE FROM delivery.hub_occupancy WHERE starts_with(hub_id, :'prefix');
            DELETE FROM delivery.hubs WHERE starts_with(hub_id, :'prefix');
            COMMIT;""")
