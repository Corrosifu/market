"""Vérifie le journal JSON des refus de la passerelle contre les cas exécutés.

Usage : python -I verifier_journal.py <journal.txt> <cas.tsv>
Variable SECRETS_A_ABSENT : valeurs (une par ligne) qui ne doivent apparaître nulle part dans le journal.
Code de sortie non nul au premier écart relevé (tous les écarts sont listés).
"""
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime

CHAMPS = {"time", "event", "status", "user_id", "role", "method", "path", "remote_addr", "request_id"}
sys.stdout.reconfigure(encoding="utf-8")
journal = open(sys.argv[1], encoding="utf-8").read()
ecarts: list[str] = []

lignes = []
for numero, brut in enumerate(journal.splitlines(), 1):
    if brut.startswith('{"time"'):
        try:
            lignes.append(json.loads(brut))
        except json.JSONDecodeError as exc:
            ecarts.append(f"ligne {numero} : JSON invalide ({exc})")

attendus: Counter = Counter()
absents = set()
for ligne in open(sys.argv[2], encoding="utf-8").read().splitlines():
    methode, chemin, obtenu, attendu, uid, role = ligne.split("\t")
    if obtenu != attendu:
        ecarts.append(f"{methode} {chemin} : HTTP {obtenu} obtenu, {attendu} attendu")
    if attendu in ("401", "403"):
        attendus[(methode, chemin, int(attendu), "" if uid == "-" else uid, "" if role == "-" else role)] += 1
    else:
        absents.add((methode, chemin))

for ligne in lignes:
    if set(ligne) != CHAMPS:
        ecarts.append(f"champs inattendus : {sorted(set(ligne) ^ CHAMPS)}")
        continue
    if ligne["event"] != "access_denied" or not isinstance(ligne["status"], int):
        ecarts.append(f"événement ou statut incorrect : {ligne}")
    if not re.fullmatch(r"[0-9a-f]{32}", ligne["request_id"]):
        ecarts.append(f"request_id incorrect : {ligne['request_id']!r}")
    if not ligne["remote_addr"]:
        ecarts.append(f"remote_addr vide : {ligne}")
    try:
        datetime.fromisoformat(ligne["time"])
    except ValueError:
        ecarts.append(f"time non ISO 8601 : {ligne['time']!r}")
    if (ligne["method"], ligne["path"]) in absents:
        ecarts.append(f"refus journalisé pour une requête réussie : {ligne}")

obtenus = Counter(
    (ligne["method"], ligne["path"], ligne["status"], ligne["user_id"], ligne["role"])
    for ligne in lignes if set(ligne) == CHAMPS
)
if obtenus != attendus:
    for cle in (attendus - obtenus):
        ecarts.append(f"ligne de refus absente : {cle}")
    for cle in (obtenus - attendus):
        ecarts.append(f"ligne de refus en trop : {cle}")
ids = [ligne.get("request_id") for ligne in lignes]
if len(set(ids)) != len(ids):
    ecarts.append("request_id en double")

for secret in filter(None, os.environ.get("SECRETS_A_ABSENT", "").splitlines()):
    if secret in journal:
        ecarts.append("une valeur secrète (jeton ou mot de passe) apparaît dans le journal")
if "Bearer" in journal or "Authorization" in journal:
    ecarts.append("l'en-tête Authorization apparaît dans le journal")

if ecarts:
    print("ECHEC :")
    for e in ecarts:
        print(" -", e)
    sys.exit(1)
print(f"OK : {len(lignes)} lignes de refus conformes, aucun secret dans {len(journal.splitlines())} lignes de journal.")
