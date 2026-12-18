"""Suivi après kill : stock, et rejeu de la même demande, toutes les 30 s pendant 4 minutes."""
import sys, time
sku = sys.argv[1]; cles = sys.argv[2:]
exec(open("ha_commande.py", encoding="utf-8").read().split('print("Essai du"')[0])
tok, adm = login("customer@market.test"), login("admin@market.test")
for k in range(9):
    _, st = stock(sku, adm)
    rej = [call("/v1/orders", {"lines": [{"sku": sku, "quantity": 1}]}, tok, c)[:2] for c in cles]
    print(f"t+{k*30:3d} s stock disponible {st['available']} réservé {st['reserved']} ; rejeu:", [(r[0], r[1].get('status')) for r in rej], flush=True)
    time.sleep(30)
