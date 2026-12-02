# Plans des requêtes de livraison

Mesure du 2026-11-24 sur PostgreSQL 16.8, Docker Desktop, réglages normaux du
planificateur (aucune désactivation des parcours séquentiels dans les mesures).
Le script [plans.sql](../../services/delivery/explain/plans.sql) crée dans une
transaction 1 000 hubs, 100 000 expéditions (80 % non terminales), et 300 000
événements synthétiques, trois par expédition, dans la partition de mai 2026.
Il analyse les tables, mesure avec les index, supprime les deux index visés,
mesure sans eux, puis fait `ROLLBACK`. Les données préexistantes sont conservées ;
les index et le jeu temporaire sont restaurés/supprimés au rollback. Aucune
mesure n'est inventée et les sorties ci-dessous sont celles de cette exécution.

```sh
COMPOSE_PROJECT_NAME=market-s3dev docker compose exec -T postgres \
  psql -X -U postgres -d market -v ON_ERROR_STOP=1 -P pager=off \
  < services/delivery/explain/plans.sql
```

Pour reproduire, appliquer d'abord les migrations du service. Les index sont
livrés dans la seconde migration. Les durées dépendent du matériel et du cache ;
il faut comparer les lignes et blocs examinés, pas promettre ces latences.

## Requête 1

Places tenues par les expéditions d'un hub, composante de la reconstruction de
l'occupation (les places manuelles se comptent séparément).

```sql
SELECT count(*) FROM delivery.shipments
WHERE hub_id = 'explain-hub-42' AND status NOT IN ('DELIVERED', 'RETURNED');
```

### Avant

```text
QUERY PLAN
--------------------------------------------------------------------------------------------------------------
 Aggregate  (cost=3723.53..3723.54 rows=1 width=8) (actual time=9.446..9.446 rows=1 loops=1)
   Buffers: shared hit=2223
   ->  Seq Scan on shipments  (cost=0.00..3723.33 rows=79 width=0) (actual time=0.106..9.436 rows=80 loops=1)
         Filter: ((status <> ALL ('{DELIVERED,RETURNED}'::text[])) AND (hub_id = 'explain-hub-42'::text))
         Rows Removed by Filter: 99942
         Buffers: shared hit=2223
 Planning:
   Buffers: shared hit=5
 Planning Time: 0.086 ms
 Execution Time: 9.458 ms
(10 rows)
```

### Après

```text
QUERY PLAN
----------------------------------------------------------------------------------------------------------------------------------
 Aggregate  (cost=274.46..274.47 rows=1 width=8) (actual time=0.124..0.125 rows=1 loops=1)
   Buffers: shared hit=82
   ->  Bitmap Heap Scan on shipments  (cost=4.90..274.26 rows=79 width=0) (actual time=0.040..0.119 rows=80 loops=1)
         Recheck Cond: ((hub_id = 'explain-hub-42'::text) AND (status <> ALL ('{DELIVERED,RETURNED}'::text[])))
         Heap Blocks: exact=80
         Buffers: shared hit=82
         ->  Bitmap Index Scan on shipment_hub_held  (cost=0.00..4.89 rows=79 width=0) (actual time=0.028..0.028 rows=80 loops=1)
               Index Cond: (hub_id = 'explain-hub-42'::text)
               Buffers: shared hit=2
 Planning:
   Buffers: shared hit=40 read=3
 Planning Time: 1.621 ms
 Execution Time: 0.155 ms
(13 rows)
```

### Justification

L'index partiel `shipment_hub_held` porte `hub_id` avec le prédicat exact
`status NOT IN ('DELIVERED', 'RETURNED')`. Dans ce volume, un hub ne retient que
80 des 100 000 expéditions : le parcours bitmap sélectionne ces lignes au lieu
de filtrer toute la table. La contrainte unique `(order_id, seller_id)` ne sert
pas ce filtre. Le coût est un ajout à l'affectation et une mise à jour lors du
passage à un état terminal ; il évite aussi d'indexer les expéditions terminées.
Sur quelques fixtures, un parcours séquentiel peut rester moins cher ; il ne
prouve pas l'absence d'index. `SET enable_seqscan = off` sert uniquement au
contrôle de disponibilité de l'index, pas à ces mesures de performance.

## Requête 2

Historique d'une expédition, sans restriction de date : toutes les partitions
sont candidates. L'API ajoute `application_order` comme départage à date égale.

```sql
SELECT status FROM delivery.shipment_events
WHERE shipment_id = 'explain-shipment-4242' ORDER BY occurred_at;
```

### Avant

```text
QUERY PLAN
-------------------------------------------------------------------------------------------------------------------------------------------------------------------
 Sort  (cost=7486.07..7486.14 rows=27 width=36) (actual time=25.105..27.775 rows=3 loops=1)
   Sort Key: shipment_events.occurred_at
   Sort Method: quicksort  Memory: 25kB
   Buffers: shared hit=4920
   ->  Gather  (cost=1000.00..7485.43 rows=27 width=36) (actual time=3.132..27.766 rows=3 loops=1)
         Workers Planned: 2
         Workers Launched: 2
         Buffers: shared hit=4920
         ->  Parallel Append  (cost=0.00..6482.73 rows=25 width=36) (actual time=0.289..5.615 rows=1 loops=3)
               Buffers: shared hit=4920
               ->  Seq Scan on shipment_events_2026_01 shipment_events_1  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2026_02 shipment_events_2  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2026_03 shipment_events_3  (cost=0.00..0.00 rows=1 width=40) (actual time=0.002..0.002 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2026_04 shipment_events_4  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2026_06 shipment_events_6  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2026_07 shipment_events_7  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2026_08 shipment_events_8  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.002 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2026_09 shipment_events_9  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2026_10 shipment_events_10  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2026_12 shipment_events_12  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2027_01 shipment_events_13  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2027_02 shipment_events_14  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2027_03 shipment_events_15  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2027_04 shipment_events_16  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2027_05 shipment_events_17  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.002 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2027_06 shipment_events_18  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2027_07 shipment_events_19  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2027_08 shipment_events_20  (cost=0.00..0.00 rows=1 width=40) (actual time=0.002..0.002 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2027_09 shipment_events_21  (cost=0.00..0.00 rows=1 width=40) (actual time=0.004..0.004 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2027_10 shipment_events_22  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2027_11 shipment_events_23  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_2027_12 shipment_events_24  (cost=0.00..0.00 rows=1 width=40) (actual time=0.002..0.002 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Seq Scan on shipment_events_default shipment_events_25  (cost=0.00..0.00 rows=1 width=40) (actual time=0.005..0.005 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
               ->  Parallel Seq Scan on shipment_events_2026_05 shipment_events_5  (cost=0.00..6481.50 rows=1 width=15) (actual time=0.860..16.797 rows=3 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
                     Rows Removed by Filter: 299997
                     Buffers: shared hit=4919
               ->  Parallel Seq Scan on shipment_events_2026_11 shipment_events_11  (cost=0.00..1.21 rows=1 width=16) (actual time=0.005..0.005 rows=0 loops=1)
                     Filter: (shipment_id = 'explain-shipment-4242'::text)
                     Rows Removed by Filter: 29
                     Buffers: shared hit=1
 Planning:
   Buffers: shared hit=512
 Planning Time: 1.617 ms
 Execution Time: 27.844 ms
(68 rows)
```

### Après

```text
QUERY PLAN
-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------
 Sort  (cost=15.58..15.65 rows=27 width=36) (actual time=0.062..0.064 rows=3 loops=1)
   Sort Key: shipment_events.occurred_at
   Sort Method: quicksort  Memory: 25kB
   Buffers: shared hit=5
   ->  Append  (cost=0.00..14.94 rows=27 width=36) (actual time=0.030..0.049 rows=3 loops=1)
         Buffers: shared hit=5
         ->  Seq Scan on shipment_events_2026_01 shipment_events_1  (cost=0.00..0.00 rows=1 width=40) (actual time=0.002..0.002 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2026_02 shipment_events_2  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2026_03 shipment_events_3  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2026_04 shipment_events_4  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Index Scan using shipment_events_2026_05_shipment_id_occurred_at_application_idx on shipment_events_2026_05 shipment_events_5  (cost=0.42..13.45 rows=3 width=15) (actual time=0.026..0.027 rows=3 loops=1)
               Index Cond: (shipment_id = 'explain-shipment-4242'::text)
               Buffers: shared hit=4
         ->  Seq Scan on shipment_events_2026_06 shipment_events_6  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2026_07 shipment_events_7  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2026_08 shipment_events_8  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2026_09 shipment_events_9  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2026_10 shipment_events_10  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2026_11 shipment_events_11  (cost=0.00..1.36 rows=1 width=16) (actual time=0.004..0.004 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
               Rows Removed by Filter: 29
               Buffers: shared hit=1
         ->  Seq Scan on shipment_events_2026_12 shipment_events_12  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2027_01 shipment_events_13  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2027_02 shipment_events_14  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2027_03 shipment_events_15  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2027_04 shipment_events_16  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2027_05 shipment_events_17  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2027_06 shipment_events_18  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2027_07 shipment_events_19  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2027_08 shipment_events_20  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2027_09 shipment_events_21  (cost=0.00..0.00 rows=1 width=40) (actual time=0.003..0.003 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2027_10 shipment_events_22  (cost=0.00..0.00 rows=1 width=40) (actual time=0.001..0.001 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2027_11 shipment_events_23  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_2027_12 shipment_events_24  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
         ->  Seq Scan on shipment_events_default shipment_events_25  (cost=0.00..0.00 rows=1 width=40) (actual time=0.000..0.000 rows=0 loops=1)
               Filter: (shipment_id = 'explain-shipment-4242'::text)
 Planning:
   Buffers: shared hit=838 read=23
 Planning Time: 3.340 ms
 Execution Time: 0.143 ms
(63 rows)
```

### Justification

L'index partitionné `shipment_event_history` commence par `shipment_id`, puis
`occurred_at` et `application_order`. Il cible trois événements parmi 300 000
et fournit aussi l'ordre utilisé par l'API. La clé primaire `(event_id,
occurred_at)` ne sert pas une recherche par expédition. Sans date dans le
filtre, il n'y a pas d'élagage de partitions : leurs plans restent visibles.
Les partitions vides ou minuscules peuvent garder un `Seq Scan`, même avec
l'index ; la partition chargée utilise bien un `Index Scan` après création de
l'index. Les sorties ne masquent pas ces choix. L'index augmente le coût de
chaque insertion et la taille de l'historique, contre une lecture sélective ;
les partitions mensuelles permettent ensuite de gérer rétention et maintenance.
Le contrôle avec `enable_seqscan = off` montre que chaque partition dispose
d'un index utilisable, indépendamment des petits volumes de test.
