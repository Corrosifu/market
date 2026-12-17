# MongoDB : validation par catégorie, exemples réels, manifeste d'images

Exécuté le 2026-12-16 sur un MongoDB 7.0.18 jetable (conteneur `ec1-mongo`, supprimé ensuite), avec le vrai code `MongoCatalog` et les vrais schémas `services/catalog/schemas/*.json`. Sortie brute : [mongodb-exemples-sortie.txt](mongodb-exemples-sortie.txt). La suite `services/catalog/tests/integration/test_product_validation.py` a aussi été relancée : 17 tests passés.

Principe : le validateur `$jsonSchema` de la collection `products` applique le schéma de la catégorie du produit (une branche `$or` par catégorie, `additionalProperties: false`). Les vendeurs, produits et offres vivent dans MongoDB ; le stock est dans PostgreSQL.

## Documents acceptés (extraits réels de la base jetable)
- Livre : `{"_id": "b-1", "title": "Les Misérables", "category": "books", "seller_id": "s-1", "attributes": {"author": "Victor Hugo", "isbn": "9782070409189"}, "created_at": ..., "status": "active"}`
- Électronique : `{"_id": "e-1", "title": "Casque audio", "category": "electronics", "seller_id": "s-1", "attributes": {"brand": "Acme", "warranty_months": 24}, ...}`

## Documents rejetés par la base (`ProductRejected`)
| Cas | Document | Résultat |
|---|---|---|
| Motif non respecté | livre avec `isbn: "pas-un-isbn"` | rejeté |
| Mauvais type | électronique avec `warranty_months: "24"` (chaîne) | rejeté |
| Attribut inconnu | livre avec une clé `$where` | rejeté |
Après les trois rejets, la collection contient toujours 2 documents. Les tests existent aussi pour une catégorie sans schéma (rejetée) et pour des documents non encodables en BSON (erreur de requête, pas un plantage).

Données de démonstration : ces exemples sont des documents de test ; les produits de la démonstration sont synthétiques et portent `provenance_kind`.

## Manifeste d'images
`data/demo/.cache/images/manifest.jsonl` (1 869 lignes) enregistre pour chaque image : clé, fichier, `sha256`, taille, dimensions, `source`, licence, auteur, `page_url`, `source_thumb_url`. Les 1 869 lignes portent un `sha256`. Répartition des sources (champ `source`) : commons 839, abo 703, illustration générée par le projet 170, openverse 151, Open Library 6. Licences les plus fréquentes : CC BY 4.0 (756), CC BY-SA 4.0 (347), CC0 (151), CC BY-SA 3.0 (123), et 170 illustrations générées sans couverture éditoriale. Le fichier est **ignoré par git** (`.gitignore:22`) : il n'est pas dans le dépôt et le dossier doit le dire. Les crédits sont servis par `/images/credits.json` du gateway.
Limite : l'existence du hash prouve l'intégrité du fichier téléchargé, pas la validité de la licence déclarée par la source ; celle-ci n'a pas été revérifiée.
