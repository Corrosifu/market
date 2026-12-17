# C2.4 : l'incrémental n'apporte pas le gain espéré (résultat négatif assumé)

Mesures déjà relevées sur le lac (durée totale d'un passage du pipeline batch) : A 233,5 s, B 298,4 s, C 324,5 s, D 304,5 s. Le second passage (incrémental) n'est donc **pas plus rapide** que le premier ; il est plus lent. À présenter comme résultat négatif, pas comme gain. Les mesures restent à répéter au moins 3 fois avant d'annoncer une médiane (non refaites ici : la pile de démonstration ne doit pas être perturbée).

Causes établies par la lecture du code (non mesurées une à une) :
1. Seule la zone `raw` est incrémentale : offsets Kafka mémorisés (`raw/kafka.py`) et marqueur de ZIP pour la démonstration (`raw/demo.py`).
2. `staging` relit toute la zone raw à chaque passage (`staging/__init__.py`, lecture complète puis `MERGE` de toute la table).
3. `consumption` recalcule les agrégats en entier et les réécrit par `overwrite` (`consumption/hubs.py`), au lieu de ne mettre à jour que les partitions touchées.
4. La pseudonymisation collecte des données sur le driver Spark.
5. Quatre sessions Spark sont démarrées par exécution ; le coût de démarrage se répète.
6. Spark tourne en `local[2]` sur Docker Desktop : peu de parallélisme, donc pas d'effet d'échelle.

Conséquence : le coût d'un passage dépend du volume total, pas du volume nouveau. Pistes non réalisées : lecture incrémentale de staging par version Delta (`readChangeFeed` ou `versionAsOf`), recalcul de consumption par partition de date, session Spark partagée.
