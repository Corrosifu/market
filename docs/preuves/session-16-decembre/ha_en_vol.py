"""Perte brutale (kill) d'une instance de order et de payment pendant que des commandes sont en vol.
Un client qui ne reçoit pas de réponse exploitable rejoue la même demande avec la même clé d'idempotence."""
import json, subprocess, sys, threading, time, uuid
sys.argv = [sys.argv[0]]
exec(open("ha_commande.py", encoding="utf-8").read().split('print("Essai du"')[0])  # réutilise call, login, docker, stock, attendre_sain
tok, adm = login("customer@market.test"), login("admin@market.test")
meilleur = (0, None)
for it in call("/v1/catalog/products?first=50")[1]["items"]:
    c, st = stock(it["sku"], adm)
    if c == 200 and st.get("available", 0) > meilleur[0]:
        meilleur = (st["available"], it["sku"])
sku = meilleur[1]
NB = min(90, meilleur[0] - 5)
print("Offre", sku, "stock", meilleur[0], "commandes en vol", NB)
_, s0 = stock(sku, adm)[0], stock(sku, adm)[1]
cles = [str(uuid.uuid4()) for _ in range(NB)]
premiere, finale = {}, {}
def passer(i):
    code, body, dt = call("/v1/orders", {"lines": [{"sku": sku, "quantity": 1}]}, tok, cles[i])
    premiere[i] = (code, body.get("status"), body.get("id"), round(dt, 2))
def lot(indices):
    for i in indices: passer(i)
fils = [threading.Thread(target=lot, args=(range(k, NB, 6),)) for k in range(6)]
t0 = time.time()
for f in fils: f.start()
time.sleep(0.4)
print("kill:", docker("kill", "market-order-1", "market-payment-1").replace("\n", " "), f"à t+{time.time()-t0:.1f} s")
for f in fils: f.join()
print("Première tentative:", dict(__import__("collections").Counter((v[0], v[1]) for v in premiere.values())))
echecs = [i for i, v in premiere.items() if v[0] != 201]
time.sleep(3)
for i in echecs:  # même clé : le service doit rejouer ou terminer l'opération, jamais en créer une seconde
    code, body, dt = call("/v1/orders", {"lines": [{"sku": sku, "quantity": 1}]}, tok, cles[i])
    finale[i] = (code, body.get("status"), body.get("id"))
print(f"Rejouées avec la même clé: {len(echecs)}", dict(__import__("collections").Counter((v[0], v[1]) for v in finale.values())))
ids = [v[2] for v in list(premiere.values()) + list(finale.values()) if v[2]]
finals = {}
for i in range(NB):
    oid = (finale.get(i) or premiere[i])[2]
    finals[i] = call(f"/v1/orders/{oid}", None, tok)[1].get("status") if oid else None
print("Statuts finals relus:", dict(__import__("collections").Counter(finals.values())))
print("Redémarrage:", docker("start", "market-order-1", "market-payment-1").replace("\n", " "), "| sain:", attendre_sain())
time.sleep(5)
_, s1 = stock(sku, adm)
conf = sum(1 for v in finals.values() if v == "CONFIRMED")
print(f"Stock {s0['available']} -> {s1['available']} (réservé {s1['reserved']}) ; commandes CONFIRMED {conf} ; écart {s0['available']-s1['available']-conf}")
print("Identifiants de commande distincts parmi les demandes:", len({(finale.get(i) or premiere[i])[2] for i in range(NB)}))
