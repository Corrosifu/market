\set ON_ERROR_STOP on
BEGIN;
SET LOCAL TIME ZONE 'UTC';
-- Jeu temporaire : 1 000 hubs, 100 000 expéditions, trois événements par expédition.
INSERT INTO delivery.hubs (hub_id, name, kind, assignable, provenance_kind)
SELECT 'explain-hub-' || i, 'Hub de mesure ' || i, 'LOCAL', false, 'synthetic_explain'
FROM generate_series(0, 999) AS i;
INSERT INTO delivery.shipments
    (id, order_id, customer_id, seller_id, status, hub_id, created_at, updated_at, provenance_kind)
SELECT 'explain-shipment-' || i, 'explain-order-' || i, 'explain-customer', 'explain-seller',
       CASE WHEN (i / 1000) % 5 = 0 THEN 'DELIVERED' ELSE 'CREATED' END,
       'explain-hub-' || (i % 1000), '2026-05-01'::timestamptz, '2026-05-03'::timestamptz,
       'synthetic_explain'
FROM generate_series(1, 100000) AS i;
INSERT INTO delivery.shipment_events
    (event_id, shipment_id, status, occurred_at, provenance_kind)
SELECT md5('explain-event-' || i)::uuid, 'explain-shipment-' || ((i - 1) / 3 + 1),
       CASE WHEN i % 3 = 1 THEN 'CREATED' WHEN i % 3 = 2 THEN 'PICKING' ELSE 'PACKED' END,
       '2026-05-01'::timestamptz + ((i - 1) % 3) * interval '1 day', 'synthetic_explain'
FROM generate_series(1, 300000) AS i;
ANALYZE delivery.shipments;
ANALYZE delivery.shipment_events;
\echo QUERY_1_AFTER
EXPLAIN (ANALYZE, BUFFERS)
SELECT count(*) FROM delivery.shipments
WHERE hub_id = 'explain-hub-42' AND status NOT IN ('DELIVERED', 'RETURNED');
\echo QUERY_2_AFTER
EXPLAIN (ANALYZE, BUFFERS)
SELECT status FROM delivery.shipment_events
WHERE shipment_id = 'explain-shipment-4242' ORDER BY occurred_at;
-- La suppression transactionnelle laisse le reste des index et les réglages normaux du planificateur.
DROP INDEX delivery.shipment_hub_held;
DROP INDEX delivery.shipment_event_history;
\echo QUERY_1_BEFORE
EXPLAIN (ANALYZE, BUFFERS)
SELECT count(*) FROM delivery.shipments
WHERE hub_id = 'explain-hub-42' AND status NOT IN ('DELIVERED', 'RETURNED');
\echo QUERY_2_BEFORE
EXPLAIN (ANALYZE, BUFFERS)
SELECT status FROM delivery.shipment_events
WHERE shipment_id = 'explain-shipment-4242' ORDER BY occurred_at;
\echo END_MEASURES
ROLLBACK;
