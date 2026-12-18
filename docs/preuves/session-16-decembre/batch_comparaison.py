"""Comparaison traitement incrémental / reconstruction du lac, sur deux MinIO jetables (pile de démonstration intacte).

Adaptation du protocole de l'annexe F : le Kafka de démonstration est figé (aucun producteur actif), l'incrément Δ
est donc l'arrivée de la seconde source, le paquet ZIP, et non de nouveaux messages Kafka.
  A  lac vierge,       entrées : Kafka seul
  B  résultat de A,    mêmes entrées (rejeu identique)
  C  résultat de A,    Kafka + ZIP (incrément)
  D  lac vierge (2e),  Kafka + ZIP (reconstruction)
Le Kafka est lu en lecture seule (aucun groupe de consommateurs). Les identifiants MinIO et la clé de pseudonymisation
sont aléatoires et propres à l'essai.
"""
import json, os, secrets, subprocess, sys, time
from pathlib import Path

ICI = Path(__file__).resolve().parent
DEMO = os.environ.get("DEMO_ZIP_DIR") or sys.exit("Définir DEMO_ZIP_DIR : chemin absolu du dossier contenant Market_English_v3.1.zip (data/demo/dataset).")
VIDE = ICI / "zip_absent"
VIDE.mkdir(exist_ok=True)
CLE = secrets.token_hex(16)
STAGES = ["raw", "staging", "curated", "consumption"]
RES = []
os.environ["MSYS_NO_PATHCONV"] = "1"


def sh(*a, check=True):
    r = subprocess.run(a, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        raise SystemExit(f"{' '.join(a[:6])} : {r.stderr[-400:]}")
    return r


class Lac:
    def __init__(self, nom):
        self.nom = nom
        self.user, self.pw = "svc" + secrets.token_hex(3), secrets.token_hex(10)
        self.root_u, self.root_p = "root" + secrets.token_hex(3), secrets.token_hex(10)

    def demarrer(self):
        sh("docker", "rm", "-f", self.nom, check=False)
        sh("docker", "run", "-d", "--name", self.nom, "--network", "market_default", "--memory", "384m",
           "-e", "ENVIRONMENT=local", "-e", f"MINIO_ROOT_USER={self.root_u}", "-e", f"MINIO_ROOT_PASSWORD={self.root_p}",
           "-e", f"MINIO_SERVICE_USER={self.user}", "-e", f"MINIO_SERVICE_PASSWORD={self.pw}", "market-minio:latest")
        for _ in range(60):
            if sh("docker", "exec", self.nom, "test", "-f", "/tmp/market-minio-ready", check=False).returncode == 0:
                return
            time.sleep(1)
        raise SystemExit("MinIO non prêt")

    def arreter(self):
        sh("docker", "rm", "-f", "-v", self.nom, check=False)

    def etape(self, stage, zip_dir, script=None, log=None):
        cmd = ["docker", "run", "--rm", "--network", "market_default", "--memory", "1500m",
               "-e", f"AWS_ACCESS_KEY_ID={self.user}", "-e", f"AWS_SECRET_ACCESS_KEY={self.pw}",
               "-e", f"S3_ENDPOINT=http://{self.nom}:9000", "-e", "KAFKA_BOOTSTRAP_SERVERS=kafka:9092",
               "-e", f"PSEUDONYMIZATION_KEY={CLE}", "-e", "DEMO_DATA_DIR=/demo", "-e", "DATA_DICTIONARY_PATH=/tmp/dict.md",
               "-v", f"{zip_dir}:/demo:ro", "-v", f"{ICI}:/preuves:ro"]
        cmd += ["market-batch:latest"] + (["python", f"/preuves/{script}"] if script else ["python", "-m", "market_batch", stage])
        t0 = time.perf_counter()
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        dt = time.perf_counter() - t0
        if log:
            Path(log).write_text(r.stdout + "\n--- stderr ---\n" + r.stderr[-6000:], encoding="utf-8")
        return r.returncode, dt, r


def scenario(nom, lac, zip_dir):
    print(f"\n### Scénario {nom} (ZIP : {'oui' if zip_dir == DEMO else 'non'})", flush=True)
    total = 0
    for s in STAGES:
        code, dt, r = lac.etape(s, zip_dir, log=ICI / "batch_logs" / f"{nom}_{s}.log")
        total += dt
        RES.append({"scenario": nom, "etape": s, "secondes": round(dt, 1), "code": code})
        print(f"  {s:12s} {dt:7.1f} s  code {code}", flush=True)
        if code:
            print(r.stderr[-800:])
            raise SystemExit("étape en échec")
    RES.append({"scenario": nom, "etape": "total", "secondes": round(total, 1), "code": 0})
    print(f"  {'total':12s} {total:7.1f} s", flush=True)


def offsets():
    out = {}
    for t in ("shipments.events", "orders.events"):
        r = sh("docker", "exec", "market-kafka-1", "/opt/kafka/bin/kafka-get-offsets.sh", "--bootstrap-server", "localhost:9092", "--topic", t)
        out[t] = r.stdout.strip()
    return out


(ICI / "batch_logs").mkdir(exist_ok=True)
print("Offsets Kafka au départ:", offsets())
a, d = Lac("bench-lac-a"), Lac("bench-lac-d")
try:
    a.demarrer(); d.demarrer()
    scenario("A", a, str(VIDE))
    code, dt, r = a.etape(None, str(VIDE), script="empreintes.py", log=ICI / "batch_logs" / "empreintes_A.log")
    scenario("B", a, str(VIDE))
    code, dt, r = a.etape(None, str(VIDE), script="empreintes.py", log=ICI / "batch_logs" / "empreintes_B.log")
    scenario("C", a, DEMO)
    code, dt, r = a.etape(None, DEMO, script="empreintes.py", log=ICI / "batch_logs" / "empreintes_C.log")
    scenario("D", d, DEMO)
    code, dt, r = d.etape(None, DEMO, script="empreintes.py", log=ICI / "batch_logs" / "empreintes_D.log")
finally:
    a.arreter(); d.arreter()
    (ICI / "batch_chronometrage.json").write_text(json.dumps(RES, indent=1), encoding="utf-8")
print("Offsets Kafka à la fin:", offsets())
