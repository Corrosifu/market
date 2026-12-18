"""Perte d'une instance de order, inventory, payment et delivery pendant le passage de commandes.

Pile de démonstration locale (passerelle http://127.0.0.1:8080). Les comptes de démonstration et leur mot de passe
public sont ceux du dépôt. Une même offre, quantité 1, sert à toutes les commandes : la variation de stock doit alors
être égale au nombre de commandes CONFIRMED. Les commandes passées s'ajoutent aux données de démonstration.
"""
import json, subprocess, sys, time, uuid, urllib.request as u, urllib.error
from datetime import datetime

B = "http://127.0.0.1:8080"
SERVICES = ["order", "inventory", "payment", "delivery"]
N = int(sys.argv[1]) if len(sys.argv) > 1 else 6


def call(path, data=None, tok=None, key=None):
    h = {"Content-Type": "application/json", "Accept": "application/json"}
    if tok: h["Authorization"] = "Bearer " + tok
    if key: h["Idempotency-Key"] = key
    r = u.Request(B + path, data=json.dumps(data).encode() if data is not None else None, headers=h)
    t0 = time.perf_counter()
    try:
        with u.urlopen(r, timeout=30) as x:
            code, body = x.status, json.loads(x.read() or b"{}")
    except urllib.error.HTTPError as e:
        code, body = e.code, {}
    except Exception as e:  # réseau
        code, body = 0, {"erreur": type(e).__name__}
    return code, body, time.perf_counter() - t0


def login(mail):
    return call("/v1/auth/login", {"email": mail, "password": "change-me-local"})[1]["access_token"]


def docker(*a):
    return subprocess.run(["docker", *a], capture_output=True, text=True).stdout.strip()


def sante():
    return {s: docker("ps", "--filter", f"name=market-{s}-", "--format", "{{.Names}}={{.Status}}").replace("\n", " ; ")
            for s in SERVICES}


def attendre_sain(n=2, delai=120):
    fin = time.time() + delai
    while time.time() < fin:
        ok = all(docker("ps", "--filter", f"name=market-{s}-", "--filter", "health=healthy", "--format", "{{.Names}}").count("\n") + 1 >= n
                 if docker("ps", "--filter", f"name=market-{s}-", "--filter", "health=healthy", "--format", "{{.Names}}") else False
                 for s in SERVICES)
        if ok: return True
        time.sleep(2)
    return False


def stock(sku, adm):
    code, body, _ = call(f"/v1/inventory/{sku}", None, adm)
    return code, body


def phase(nom, sku, tok, adm):
    print(f"\n### {nom}")
    c0, s0 = stock(sku, adm)
    res = []
    for i in range(N):
        code, body, dt = call("/v1/orders", {"lines": [{"sku": sku, "quantity": 1}]}, tok, str(uuid.uuid4()))
        oid = body.get("id")
        etat = call(f"/v1/orders/{oid}", None, tok)[1].get("status") if oid else None
        res.append((code, body.get("status"), etat, dt))
        print(f"  commande {i+1}: HTTP {code}, statut {body.get('status')}, relu {etat}, {dt:.2f} s")
    lectures = [call("/v1/catalog/products?first=1")[0] for _ in range(20)]
    c1, s1 = stock(sku, adm)
    conf = sum(1 for r in res if r[1] == "CONFIRMED")
    print(f"  lectures du catalogue: {lectures.count(200)}/20 HTTP 200")
    print(f"  stock avant {json.dumps(s0)[:160]}")
    print(f"  stock après {json.dumps(s1)[:160]}")
    print(f"  commandes CONFIRMED: {conf}/{N}, incohérences statut POST/relu: {sum(1 for r in res if r[1] != r[2])}")
    return res, s0, s1


print("Essai du", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
tok, adm = login("customer@market.test"), login("admin@market.test")
sku = None
for it in call("/v1/catalog/products?first=50")[1]["items"]:
    c, st = stock(it["sku"], adm)
    if c == 200 and st.get("available", 0) >= 3 * N + 20:
        sku = it["sku"]; break
assert sku, "aucune offre avec assez de stock"
print("Offre utilisée:", sku)
print("Instances avant:", json.dumps(sante(), ensure_ascii=False, indent=1))
phase("Phase 1 — deux instances de chaque service", sku, tok, adm)
arretes = [f"market-{s}-1" for s in SERVICES]
print("\nArrêt:", docker("stop", *arretes).replace("\n", " "))
time.sleep(3)
print("Instances pendant:", json.dumps(sante(), ensure_ascii=False, indent=1))
phase("Phase 2 — une instance sur deux arrêtée pour order, inventory, payment, delivery", sku, tok, adm)
print("\nRedémarrage:", docker("start", *arretes).replace("\n", " "))
print("Instances saines revenues:", attendre_sain())
print("Instances après:", json.dumps(sante(), ensure_ascii=False, indent=1))
phase("Phase 3 — instances rétablies", sku, tok, adm)
