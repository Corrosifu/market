# 0018. Haute disponibilité : redondance applicative et Kafka à trois brokers, autres bases en instance unique

- Statut : accepté
- Date : 2026-12-13

## Contexte

Le sujet demande une architecture scalable et résiliente fondée sur des systèmes de haute disponibilité. Market tourne sur un seul poste, avec Docker Compose. La résilience face à la panne d'un service est déjà couverte dans le code (délais, relances, disjoncteur et cloisonnement : [ADR 0009](0009-resilience-des-appels-http.md) ; saga reprenable, outbox et idempotence : [ADR 0010](0010-saga-et-idempotence.md)). Il restait à savoir si la plateforme survit à la perte d'une **instance** d'un service, et jusqu'où la redondance de l'infrastructure est réaliste sur un poste de travail. Le poste de développement dispose de 15,8 Go de mémoire, dont environ 0,5 Go reste libre avec la pile complète démarrée.

## Options étudiées

| Option | Avantages | Inconvénients |
|---|---|---|
| A. Deux instances de chaque service applicatif derrière la gateway, démonstration par `make ha-check` | Aucun changement de code ni de configuration par défaut ; coût d'environ 85 Mo par instance ; la panne d'une instance est visible et mesurable | Ne protège ni les bases, ni le broker, ni le stockage objet, ni la gateway |
| B. Réplique PostgreSQL, ensemble de réplication MongoDB, trois brokers Kafka, MinIO distribué | Couvre les données et le bus | Environ 2 Go de mémoire en plus et une procédure de bascule à écrire et à tester : hors de portée du poste et du délai avant le gel du code du 13 décembre, sauf la partie Kafka réalisée ensuite (voir plus bas) |
| C. Kubernetes avec plusieurs nœuds | Cible de production réaliste | Un seul poste physique : la redondance matérielle reste fictive ; coût de mise en place élevé |
| D. Ne rien faire et décrire la limite | Aucun risque de régression | Aucune preuve de tolérance à la panne d'une instance |

## Décision

Option A, avec les options B et C décrites comme la cible de production, sans les réaliser.

- **Mécanisme.** `docker compose up --scale <service>=2` crée une seconde instance. La gateway NGINX résout le nom du service par le DNS de Docker (`resolver 127.0.0.11 valid=10s`) et répartit les requêtes entre les adresses obtenues.
- **Démonstration.** `make ha-check` (script `scripts/ops/ha_check.py`) lance la seconde instance de `catalog`, `order`, `auth`, `inventory`, `delivery` et `payment`, vérifie que les deux répondent, arrête l'une, envoie 40 requêtes et vérifie l'absence d'erreur, puis la redémarre.
- **Ce que la mesure établit.** Pour `catalog`, `order` et `auth`, 40 réponses 200 sur 40 avant et après l'arrêt d'une instance. Pour `inventory` et `delivery`, 40 réponses 404 sur 40 : le service répond, la ressource de test n'existe pas ; la preuve est plus faible. `payment` n'est pas exposé par la gateway : on vérifie seulement ses deux instances saines.

## Conséquences

- La plateforme tolère l'arrêt d'une instance de chaque service applicatif, tant que les bases, le bus et le stockage restent disponibles.
- **Instance unique, assumée :** PostgreSQL, MongoDB, MinIO, NGINX, Spark, Hive Metastore, Prometheus et Grafana. Tout tourne sur une seule machine : un redémarrage de l'hôte arrête l'ensemble.
- **Kafka à 3 brokers (mise à jour du 17 décembre) :** cluster KRaft de trois nœuds (brokers et contrôleurs), réplication 3, `min.insync.replicas` 2, producteurs en `acks=all`. Essai : le broker qui dirigeait la partition a été arrêté, la direction est passée à un autre nœud, observée après une attente fixe de 12 secondes (le délai de bascule n'est pas mesuré), et les 200 messages écrits avant et pendant la panne ont tous été relus. Les trois brokers tournent sur la même machine : cela couvre la panne d'un processus, pas celle de l'hôte. Le mécanisme est démontré à part (`make kafka-ha-check`), pas dans une saga complète ; relevé complet : [Kafka à trois brokers](../preuves/kafka-3-brokers.md).
- **Non démontré :** une commande complète (saga) pendant l'arrêt d'une instance ; la reprise des tâches de fond lorsque deux instances les exécutent ; la perte d'un composant d'infrastructure.
- Le doublement dépend de la mémoire du poste ; sur un poste chargé, il faut fermer les autres programmes avant la démonstration.
- Cible de production : trois brokers Kafka sur trois machines, réplique PostgreSQL avec bascule automatique, ensemble de réplication MongoDB, MinIO distribué, plusieurs instances par service sur Kubernetes, sur plusieurs machines.

## Réversibilité

La commande est opt-in : la pile par défaut ne change pas. Supprimer `scripts/ops/ha_check.py` et la cible `ha-check` du `Makefile` suffit à revenir à l'état précédent ; la seconde instance s'arrête avec `docker compose up -d --scale <service>=1 <service>`.

## Alternatives écartées

« Pourquoi ne pas répliquer aussi les bases et le bus ? » Parce que cela demande environ 2 Go de mémoire de plus, une procédure de bascule à écrire et à tester, et qu'un seul poste physique ne donne qu'une redondance fictive (options B et C). Le choix retenu démontre ce qui est démontrable sur le poste (la panne d'une instance applicative) et nomme le reste comme cible de production.
