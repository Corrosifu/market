# Kafka à trois brokers : preuves

Relevé du 17 décembre 2026, sur la pile de démonstration (profils `core`, `data`, `stream`, `obs`). Sortie brute : [kafka-3-brokers-sortie.txt](kafka-3-brokers-sortie.txt). Script : `scripts/ops/kafka_preuves.sh` ; la partie perte d'un broker se rejoue seule par `make kafka-ha-check`.

## Configuration

Cluster KRaft de trois nœuds (brokers et contrôleurs), quorum à trois votants, réplication 3, `min.insync.replicas` 2. Les producteurs écrivent en `acks=all`. Les clients utilisent la liste des trois brokers. Définition : `docker-compose.yml`, services `kafka`, `kafka-2` et `kafka-3`.

## Résultats

| Essai | Résultat |
|---|---|
| Quorum | Trois votants, un leader de quorum. |
| Sujets `shipments.events` et `hubs.alerts` | Réplication 3, ISR complet, mêmes membres 1, 2 et 3. |
| Perte du broker qui dirige la partition, avec 100 messages écrits avant et 100 pendant la panne | Sur la partition d'essai, la direction passe à un autre nœud ; 200 valeurs distinctes relues sur 200 attendues. |
| Perte de deux brokers sur trois | Les écritures en `acks=all` sont refusées (`NOT_ENOUGH_REPLICAS`) ; le message refusé n'est pas accepté, ni avant ni après le retour des brokers. |
| Retour des brokers | L'ISR complet est rétabli ; une écriture réussit de nouveau. |
| Chaîne réelle, un broker arrêté, rafale de 285 événements sur `HUB-LOC-1` | 285 événements publiés, 0 doublon ; une alerte de plus sur `hubs.alerts` (1 puis 2) ; le hub passe de `OPEN` à `SATURATED`. |

## Ce que cela établit, et ce que cela n'établit pas

- Sur la partition d'essai, l'arrêt du broker qui la dirige n'a fait perdre aucun message. Pendant la rafale applicative, `kafka-2` était arrêté mais la sortie ne montre pas qu'il dirigeait les sujets applicatifs (le broker 1 les dirigeait aux relevés initial et final) : la bascule de leader n'a été éprouvée que sur la partition d'essai.
- Avec deux brokers perdus, le système refuse d'écrire plutôt que d'accepter un message qu'il ne pourrait pas répliquer : c'est le comportement voulu de `min.insync.replicas`.
- **Limite.** Les trois brokers tournent sur la même machine : cela couvre la panne d'un processus, pas celle de l'hôte ni du disque. La haute disponibilité des autres briques d'infrastructure reste non démontrée (voir l'[ADR 0018](../adr/0018-haute-disponibilite.pdf)).
- **Limite de mesure.** La rafale a été jouée une fois, avec un seul broker arrêté. Le compteur d'occupation du service de livraison (142 places sur 300) n'est pas la présence physique calculée par Spark : le statut `SATURATED` vient de l'alerte, pas du compteur.
- Le délai de bascule n'est pas mesuré : on a attendu 12 secondes, puis constaté que la direction avait changé. Un délai chiffré reste à mesurer.
- La comparaison porte sur des quantités (200 messages écrits, 200 relus), pas sur les identifiants des messages ; le « 0 doublon » de la rafale est le compte du simulateur.
