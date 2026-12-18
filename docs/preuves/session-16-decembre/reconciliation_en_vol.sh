#!/bin/sh
# Réconciliation après ha_en_vol.py : à lancer environ une minute après l'essai (boucle de reprise des sagas : 10 s, saga bloquée après 60 s).
SKU=$1
export MSYS_NO_PATHCONV=1
echo "Commandes de l'offre $SKU par statut (toutes dates) :"
docker exec market-postgres-1 psql -U postgres -d market -c "select o.status, count(*) n, min(o.ordered_at) premiere, max(o.ordered_at) derniere from orders.orders o join orders.order_lines l on l.order_id=o.id where l.sku='$SKU' and o.ordered_at > now() - interval '3 hours' group by 1"
echo "Stock de l'offre :"
docker exec market-postgres-1 psql -U postgres -d market -c "select sku, available, reserved, on_hand from inventory.stock where sku='$SKU'"
