# 0010. Saga et idempotence des écritures distribuées

- Statut : accepté
- Date : 2026-12-03

## Contexte

La confirmation d'une commande traverse plusieurs services qui valident leurs propres écritures. Une étape peut échouer après qu'une autre a déjà modifié le stock ou le paiement. Le client et les consommateurs Kafka peuvent également répéter une opération lorsque l'accusé de réception est perdu.

## Options étudiées

| Option | Avantages | Inconvénients |
| --- | --- | --- |
| Transaction distribuée | Une décision de validation commune | Couple les services et exige la participation de chaque ressource au protocole |
| Saga orchestrée par `order` | Rend explicites la progression et les compensations | Demande de gérer les reprises et les états intermédiaires |
| Chorégraphie par événements | Chaque service réagit aux événements qu'il connaît | La séquence et les compensations se retrouvent réparties entre les services |

## Décision

`order` coordonne la réservation du stock et le paiement avant de confirmer la commande. Chaque service valide sa propre transaction. Après un échec, la saga compense les effets déjà acquis, par exemple en libérant le stock après un refus du paiement. Une relance conserve l'identité de l'opération pour éviter une seconde réservation ou un second paiement. La même clé d'idempotence identifie une même demande, et sa réutilisation avec un contenu différent est un conflit.

La confirmation et l'inscription d'`OrderConfirmed.v1` dans l'outbox partagent une transaction locale. La publication Kafka peut être répétée si l'acquittement de l'envoi est perdu. L'identifiant stable de l'événement permet au consommateur de dédoublonner son effet.

## Conséquences

La cohérence entre services est progressive. Un échec de transport laisse parfois temporairement l'appelant sans résultat connu alors que l'écriture distante a abouti. Les opérations idempotentes permettent une reprise avec la même identité, et les compensations sont des écritures métier distinctes.

La saga de création d'un produit peut laisser un produit `inactive` orphelin si le processus s'arrête après la création et avant l'activation ou la compensation. Cette limite est assumée : aucun balayage automatique de ces produits n'est prévu.

## Alternative écartée à citer à l'oral

Une transaction distribuée imposerait de coordonner la validation des différents services et de leur stockage. La saga conserve les transactions locales et rend explicites les effets à compenser lorsqu'une étape échoue.
