# 0007. Photos des produits dans MinIO

- Statut : accepté
- Date : 2026-12-01

## Contexte

Le sujet exige un stockage objet. L'étape S6 y place les photos du catalogue. Les fichiers sources sont collectés une fois, redimensionnés et recompressés, puis distribués avec leurs empreintes. Les licences CC BY et CC BY-SA imposent l’attribution. Le chargeur publie `credits.json` avec le titre, l’auteur, la licence, le lien vers la source et la mention des modifications. L’hypothèse d’une démonstration entièrement hors ligne suppose que le paquet et les images de conteneurs soient déjà disponibles localement.

## Options étudiées

| Option | Avantage | Inconvénient |
|---|---|---|
| Compartiment lisible et proxy de même origine | URL stable et stockage objet | Les objets sont publics par conception |
| Compartiment privé et URL présignées | Contrôle d'accès par objet | Expiration, renouvellement et exposition de l'adresse MinIO |
| Flux relayé par le catalogue | Contrôle applicatif | Trafic binaire et dépendance de lecture ajoutés au catalogue |
| Volume servi par NGINX | Service statique simple | Écarte le stockage objet pour les photos |

## Décision

Le chargeur publie les WebP et leurs crédits dans `product-images` en utilisant HTTP et SigV4 de la bibliothèque standard. Ce périmètre S3 réduit évite une nouvelle dépendance. Chaque objet porte son SHA-256 en métadonnée pour que le chargeur puisse reprendre un import en ne renvoyant que les objets nouveaux ou modifiés.

La politique permet au public uniquement `s3:GetObject` sur `arn:aws:s3:::product-images/*`. Le catalogue expose les chemins de même origine que la gateway sert sur la route `/images/`. MinIO est joignable par les conteneurs du réseau Compose. L’API et la console sont publiées sur la boucle locale, respectivement sur `127.0.0.1:9000` et `127.0.0.1:9001`. Le compartiment ne contient aucune donnée personnelle du jeu, hormis les noms d’auteurs requis par les licences.

## Conséquences

Le profil `data` est nécessaire pour voir les photos. L'interface prévoit ses vignettes SVG de repli. Le projet MinIO est archivé en amont et le maintien de cette brique reste une limite.

Le chargeur utilise le compte racine MinIO pour créer le compartiment, publier les objets et appliquer la politique. C’est une limite assumée pour la démonstration locale. Un compte de service limité à `product-images` est envisagé pour une évolution ultérieure.

Sur la pile, l’équipe a mesuré 1 802 objets envoyés au premier chargement et 0 au second. Une photo lue anonymement a rendu HTTP 200 avec l’empreinte attendue. La liste anonyme de `product-images` et la lecture anonyme dans `raw` ont rendu HTTP 403. Une clé inexistante a rendu HTTP 404. La politique appliquée par le chargeur vise uniquement `product-images`. L’absence d’accès anonyme dans `staging`, `curated` et `consumption` reste une hypothèse non mesurée lors de cet essai.

## Alternatives écartées

- Le compartiment privé à URL présignées ajouterait une signature à la lecture et des liens à renouveler pour des photos publiques. Il faudrait aussi rendre l’adresse utilisée dans la signature accessible au navigateur.
- Le relais par le catalogue lui ferait traiter le trafic des fichiers et dépendre de MinIO pour servir les photos. La gateway peut servir directement les objets avec les chemins publics fournis par le catalogue.
- Un volume servi par NGINX simplifierait le service des fichiers, mais les photos sortiraient du stockage objet demandé par le sujet.
