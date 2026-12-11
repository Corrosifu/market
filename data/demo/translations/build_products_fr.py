"""Construit la table versionnée products_fr.csv (id produit, nom et description en français).

Outil de préparation hors ligne, déterministe, sans IA dans le produit : les noms de produits réels
viennent de real_names_fr.tsv (table relue par échantillon), les noms synthétiques sont composés par
dictionnaires. Aucune caractéristique n'est inventée : la description ne reprend que le type, la
catégorie et le caractère synthétique de l'article.

Usage : python build_products_fr.py --source DOSSIER_V3 --out products_fr.csv [--sample echantillon.csv]
"""

import argparse
import csv
import hashlib
import json
import os
import re
import sys

CATEGORY_FR = {
    "automotive": "Automobile",
    "baby": "Bébé et puériculture",
    "bags_textiles": "Sacs et textiles",
    "beauty": "Beauté",
    "books": "Livres",
    "clothing": "Vêtements",
    "electronics": "Électronique",
    "furniture": "Mobilier",
    "garden": "Jardin",
    "grocery": "Épicerie",
    "health_household": "Santé et entretien",
    "jewellery": "Bijouterie",
    "kitchen_dining": "Cuisine et art de la table",
    "lighting": "Éclairage",
    "musical_instruments": "Instruments de musique",
    "other_gifts": "Idées cadeaux",
    "pet_supplies": "Animalerie",
    "seasonal": "Articles de saison",
    "shoes": "Chaussures",
    "sports_outdoors": "Sport et plein air",
    "stationery_craft": "Papeterie et loisirs créatifs",
    "storage": "Rangement",
    "tools_home_improvement": "Outillage et bricolage",
    "toys": "Jouets",
    "video_games": "Jeux vidéo",
    "wall_art": "Décoration murale",
}

MODIFIERS_FR = {
    "Classic": "Classique",
    "Compact": "Compacte",
    "Premium": "Premium",
    "Everyday": "Quotidienne",
    "Essential": "Essentielle",
    "Deluxe": "Deluxe",
    "Eco": "Éco",
    "Studio": "Studio",
    "Urban": "Urbaine",
    "Nordic": "Nordique",
    "Alpine": "Alpine",
    "Coastal": "Côtière",
    "Heritage": "Héritage",
    "Smart": "Connectée",
    "Lite": "Légère",
    "Pro": "Pro",
    "Mini": "Mini",
    "Max": "Max",
    "Home": "Maison",
    "Travel": "Voyage",
}

TYPES_FR = {
    "Wireless Earbuds": "Écouteurs sans fil",
    "Bluetooth Speaker": "Enceinte Bluetooth",
    "USB-C Charger 65W": "Chargeur USB-C 65 W",
    "Power Bank 20000mAh": "Batterie externe 20 000 mAh",
    "Smartwatch": "Montre connectée",
    "Webcam 1080p": "Webcam 1080p",
    "Mechanical Keyboard": "Clavier mécanique",
    "Wireless Mouse": "Souris sans fil",
    "Smart Plug": "Prise connectée",
    "Action Camera": "Caméra d'action",
    "E-Reader": "Liseuse",
    "Portable Monitor 15 inch": "Écran portable 15 pouces",
    "Novel": "Roman",
    "Cookbook": "Livre de cuisine",
    "Travel Guide": "Guide de voyage",
    "Science Primer": "Initiation aux sciences",
    "Graphic Novel": "Bande dessinée",
    "Biography": "Biographie",
    "Self-Help Handbook": "Manuel de développement personnel",
    "Children's Picture Book": "Album illustré pour enfants",
    "History Reader": "Lecture d'histoire",
    "Poetry Collection": "Recueil de poésie",
    "T-Shirt": "T-shirt",
    "Hoodie": "Sweat à capuche",
    "Jeans": "Jean",
    "Rain Jacket": "Veste de pluie",
    "Wool Jumper": "Pull en laine",
    "Running Shorts": "Short de course",
    "Summer Dress": "Robe d'été",
    "Socks 5-Pack": "Lot de 5 paires de chaussettes",
    "Baseball Cap": "Casquette de baseball",
    "Leggings": "Legging",
    "Running Shoes": "Chaussures de course",
    "Leather Boots": "Bottes en cuir",
    "Canvas Sneakers": "Baskets en toile",
    "Sandals": "Sandales",
    "Slippers": "Chaussons",
    "Hiking Boots": "Chaussures de randonnée",
    "Yoga Mat": "Tapis de yoga",
    "Dumbbell Set": "Set d'haltères",
    "Camping Tent 2-Person": "Tente de camping 2 personnes",
    "Sleeping Bag": "Sac de couchage",
    "Insulated Water Bottle": "Gourde isotherme",
    "Trekking Poles": "Bâtons de randonnée",
    "Resistance Bands Set": "Set de bandes élastiques",
    "Football": "Ballon de football",
    "Bike Helmet": "Casque de vélo",
    "Jump Rope": "Corde à sauter",
    "Moisturising Cream": "Crème hydratante",
    "Shampoo": "Shampooing",
    "Sunscreen SPF50": "Crème solaire SPF 50",
    "Lip Balm": "Baume à lèvres",
    "Eau de Parfum": "Eau de parfum",
    "Hand Cream": "Crème pour les mains",
    "Face Mask Set": "Set de masques pour le visage",
    "Body Wash": "Gel douche",
    "Vitamin C Tablets": "Comprimés de vitamine C",
    "First Aid Kit": "Trousse de premiers secours",
    "Laundry Detergent": "Lessive",
    "Dish Soap": "Liquide vaisselle",
    "Kitchen Paper Towels 6-Pack": "Lot de 6 rouleaux d'essuie-tout",
    "Disinfectant Wipes": "Lingettes désinfectantes",
    "Bin Liners": "Sacs poubelle",
    "Extra Virgin Olive Oil": "Huile d'olive vierge extra",
    "Spaghetti": "Spaghettis",
    "Coffee Beans": "Café en grains",
    "Green Tea Bags": "Sachets de thé vert",
    "Dark Chocolate": "Chocolat noir",
    "Muesli": "Muesli",
    "Wildflower Honey": "Miel de fleurs sauvages",
    "Basmati Rice": "Riz basmati",
    "Tomato Sauce": "Sauce tomate",
    "Dog Leash": "Laisse pour chien",
    "Cat Scratching Post": "Arbre à chat griffoir",
    "Dry Dog Food 5kg": "Croquettes pour chien 5 kg",
    "Aquarium Filter": "Filtre d'aquarium",
    "Clumping Cat Litter": "Litière agglomérante pour chat",
    "Rubber Chew Toy": "Jouet à mâcher en caoutchouc",
    "Wild Bird Seed Mix": "Mélange de graines pour oiseaux",
    "Car Phone Mount": "Support de téléphone pour voiture",
    "Jump Starter": "Booster de démarrage",
    "Tyre Inflator": "Gonfleur de pneus",
    "Seat Cover Set": "Set de housses de siège",
    "Dash Camera": "Caméra embarquée",
    "Wiper Blades Pair": "Paire de balais d'essuie-glace",
    "Microfibre Cloth Pack": "Lot de chiffons en microfibre",
    "Cordless Drill 18V": "Perceuse sans fil 18 V",
    "Screwdriver Set": "Set de tournevis",
    "Tape Measure 5m": "Mètre ruban 5 m",
    "Spirit Level": "Niveau à bulle",
    "Paint Roller Kit": "Kit de rouleaux de peinture",
    "Wall Plug Assortment": "Assortiment de chevilles",
    "LED Work Light": "Lampe de chantier LED",
    "Baby Monitor": "Babyphone",
    "Nappies Pack": "Paquet de couches",
    "Pushchair Organiser": "Organiseur de poussette",
    "Feeding Bottle Set": "Set de biberons",
    "Teething Toy": "Jouet de dentition",
    "Cot Blanket": "Couverture de lit bébé",
    "Strategy Game": "Jeu de stratégie",
    "Racing Game": "Jeu de course",
    "Co-op Puzzle Game": "Jeu de réflexion coopératif",
    "Indie Platformer": "Jeu de plateforme indépendant",
    "Wireless Game Controller": "Manette de jeu sans fil",
    "Gaming Headset": "Casque de jeu",
    "Acoustic Guitar": "Guitare acoustique",
    "Ukulele": "Ukulélé",
    "Digital Piano 61 Keys": "Piano numérique 61 touches",
    "Drum Practice Pad": "Pad d'entraînement pour batterie",
    "Guitar Strings Set": "Jeu de cordes de guitare",
    "Harmonica": "Harmonica",
    "Clip-On Tuner": "Accordeur à pince",
    "Office Chair": "Chaise de bureau",
    "Bookshelf": "Bibliothèque",
    "Standing Desk": "Bureau assis-debout",
    "Bedside Table": "Table de chevet",
    "Bean Bag": "Pouf poire",
    "Shoe Rack": "Meuble à chaussures",
}

TRANSLATION_FILE_COLUMNS = ["product_id", "name_fr", "description_fr", "provenance_kind"]


def load_real(path):
    table = {}
    with open(path, encoding="utf-8", newline="") as fh:
        rows = fh.read().split("\n")
    for row in rows[1:]:
        if row:
            en, fr = row.split("\t")
            table[en] = fr
    return table


def synthetic_name(product):
    brand = product["synthetic_brand"]
    rest = product["name"]
    if not rest.startswith(brand + " "):
        raise ValueError("marque introuvable : " + rest)
    rest = rest[len(brand) + 1 :]
    modifier, rest = rest.split(" ", 1)
    suffix = ""
    match = re.search(r" Mk(\d+)$", rest)
    if match:
        suffix = " (série " + match.group(1) + ")"
        rest = rest[: match.start()]
    return (
        TYPES_FR[rest] + " " + brand + ", gamme " + MODIFIERS_FR[modifier] + suffix,
        TYPES_FR[rest],
        brand,
        MODIFIERS_FR[modifier],
    )


def build(source, real_file):
    real = load_real(real_file)
    rows = []
    for line in open(os.path.join(source, "products.jsonl"), encoding="utf-8"):
        p = json.loads(line)
        category = CATEGORY_FR[p["category_id"]]
        if p["product_origin"] == "real_source_name":
            name = real[p["name"]]
            desc = (
                "Article de la catégorie « "
                + category
                + " », dont la désignation du catalogue de référence est traduite en français. "
                "Fiche synthétique de démonstration : aucune caractéristique réelle n'est affirmée."
            )
            kind = "translated_from_source_name"
        else:
            name, type_fr, brand, mod = synthetic_name(p)
            desc = (
                type_fr
                + " fictif d'une marque fictive (« "
                + brand
                + " », gamme "
                + mod
                + "), catégorie « "
                + category
                + " ». "
                "Article synthétique créé pour la démonstration : aucune caractéristique réelle n'est affirmée."
            )
            kind = "synthetic_translation"
        rows.append(
            {
                "product_id": p["_id"],
                "name_fr": name,
                "description_fr": desc,
                "provenance_kind": kind,
                "_en": p["name"],
                "_cat": p["category_id"],
            }
        )
    rows.sort(key=lambda r: r["product_id"])
    return rows


def write(rows, out, sample):
    with open(out, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=TRANSLATION_FILE_COLUMNS, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    if sample:
        tiers = sorted(
            rows, key=lambda r: hashlib.sha256(("20261206|echantillon|" + r["product_id"]).encode()).hexdigest()
        )
        by_cat, picked = {}, []
        for r in tiers:
            by_cat.setdefault(r["_cat"], 0)
            if by_cat[r["_cat"]] < 6 and len(picked) < 150:
                by_cat[r["_cat"]] += 1
                picked.append(r)
        with open(sample, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(["product_id", "categorie", "nom_source", "nom_fr", "origine"])
            for r in sorted(picked, key=lambda r: (r["_cat"], r["product_id"])):
                w.writerow([r["product_id"], r["_cat"], r["_en"], r["name_fr"], r["provenance_kind"]])


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--real-fr", default=os.path.join(here, "real_names_fr.tsv"))
    ap.add_argument("--sample")
    a = ap.parse_args()
    rows = build(a.source, a.real_fr)
    write(rows, a.out, a.sample)
    print(len(rows), "lignes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
