# Preuve : Time Travel Delta (version, différence, retour arrière)

Exécutée le 2026-12-16 par `data/spark_jobs/batch/preuves/time_travel.py`, dans un conteneur jetable de l'image `market-batch:latest` (lac local sur tmpfs, sans MinIO ni pile de démonstration). Sortie complète : [time-travel-sortie.txt](time-travel-sortie.txt).

Ce qui est montré, sur la table `curated/order_lines` produite par le vrai code `build_order_lines` :
- `DESCRIBE HISTORY` : version 0 (création), 1 (contrainte CHECK), 2 et 3 (deux fusions), puis 4 (RESTORE).
- `versionAsOf=2` (premier chargement) : 2 lignes. Version courante : 3 lignes.
- Différence : la ligne C-1/1 passe de quantité 2 à 3 et la ligne C-2/1 est apparue.
- La contrainte `quantity > 0` refuse une quantité nulle (`DeltaInvariantViolationException`, contrainte `quantity_positive`).
- `RESTORE` à la version 2 : l'état courant redevient identique au premier chargement (comparaison `exceptAll` dans les deux sens).

Limites : lac local jetable, pas le lac MinIO de la démonstration ; données synthétiques de 3 lignes ; aucune mesure de durée ou de volume.
