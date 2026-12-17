# Preuve : moindre privilège sur MinIO

Exécutée le 2026-12-16 par `infra/minio/tests/matrice-droits.sh` sur un MinIO jetable (même script de démarrage et mêmes politiques que le dépôt, sur le binaire de l'image `market-minio`). Sortie : [minio-matrice-sortie.txt](minio-matrice-sortie.txt).

Trois identités s'ajoutent au compte de service historique (politique `market-lakehouse`, inchangée) : `ingestion` (politique `market-ingestion`), `traitement` (`market-traitement`), `consultation` (`market-consultation`). Politiques versionnées dans `infra/minio/policies/`. Les comptes ne sont créés que si leurs variables `MINIO_INGEST_*`, `MINIO_PROCESS_*`, `MINIO_READ_*` sont définies (voir `.env.example`) : sans elles, le comportement actuel est inchangé.

| Identité | Lister raw | Lire raw | Écrire raw | Suppr. raw | Écrire staging | Lire consumption | Écrire consumption | Suppr. consumption |
|---|---|---|---|---|---|---|---|---|
| Compte de service historique | oui | oui | oui | oui | oui | oui | oui | oui |
| Ingestion | oui | oui | oui | refusé | refusé | refusé | refusé | refusé |
| Traitement | oui | oui | refusé | refusé | oui | oui | oui | oui |
| Consultation | refusé | refusé | refusé | refusé | refusé | oui | refusé | refusé |

Autres résultats : lecture anonyme de `raw` et `consumption` : HTTP 403 ; démarrage sans variable de rôle : 1 seul compte créé ; 4 garde-fous (identifiant sans mot de passe, mot de passe d'exemple hors local, mot de passe égal à celui du compte racine, identifiant dupliqué) : démarrage refusé, code 1.

Compatibilité Delta : avec l'identité `traitement` et l'image batch réelle, Spark S3A réussit création, ajout, DELETE, OPTIMIZE, VACUUM 0 h, relecture sur staging, et création et réécriture sur curated et consumption ; l'écriture dans `raw` est refusée (`AccessDenied`). Un contrôle négatif retire `s3:DeleteObject` de la politique : le résultat est identique, ce qui laisse penser que la suppression physique n'est pas nécessaire aux opérations testées. Non vérifié : un VACUUM qui supprimerait réellement des fichiers anciens (la rétention de 0 h a été forcée mais aucun fichier obsolète n'a été prouvé supprimé).

Limites : Le compose transmet désormais les six variables de rôle au conteneur MinIO (vides par défaut), mais aucun service n'utilise ces identités : la pile de démonstration tourne toujours avec le compte de service historique. Avec un `.env` copié de `.env.example`, trois comptes aux mots de passe d'exemple sont créés au démarrage (acceptable en local). La politique `traitement` conserve `s3:DeleteObject` par prudence (VACUUM) ; le contrôle négatif montre qu'il n'est pas nécessaire aux opérations testées, donc ce droit n'est pas démontré indispensable. Le basculement (injecter les identifiants par service) reste à décider et à tester sur la pile complète.
