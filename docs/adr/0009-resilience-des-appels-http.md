# 0009. Borner et isoler les appels HTTP entre services

- Statut : accepté
- Date : 2026-12-03

## Contexte

Une commande dépend notamment du stock et du paiement. Face à un service lent ou indisponible, les appels en attente consomment des ressources chez l'appelant. Une erreur de transport peut aussi survenir après la validation d'une écriture distante.

## Options étudiées

| Option | Avantages | Inconvénients |
| --- | --- | --- |
| Délai maximal seul | Borne l'attente de chaque tentative | Les nouveaux appels continuent de solliciter une dépendance en panne |
| Relances systématiques | Peut absorber un incident bref | Amplifie la charge et peut répéter une écriture |
| Délai, relances sélectives, disjoncteur et bulkhead | Traite les pannes transitoires, les pannes durables et la saturation locale | Plusieurs limites à configurer et à observer |

## Décision

- Un délai maximal (`timeout`) borne chaque tentative HTTP.
- Les relances (`retry`) sont bornées et réservées aux erreurs transitoires sur les opérations dont la répétition est sûre. Pour une écriture idempotente, une relance réutilise la même clé. Un refus métier suit le traitement prévu par la saga.
- Le disjoncteur cesse de solliciter une dépendance qui accumule les échecs. Après le délai de réouverture, une tentative de contrôle permet de rétablir les appels si la dépendance répond de nouveau.
- Le cloisonnement (`bulkhead`) limite les appels simultanés vers une dépendance pour préserver la capacité de traitement des autres appels.

Dans `order`, les délais, le nombre de relances et les seuils relèvent de la configuration ; `catalog` et `dashboard_api` utilisent des valeurs fixées dans leur code (limite assumée). Les écritures et leurs compensations suivent l'[ADR 0010](0010-saga-et-idempotence.md).

## Conséquences

Chaque tentative a une durée bornée, tandis que les relances et leurs délais d'attente s'ajoutent à la latence totale. Un échec rapide est possible lorsque le disjoncteur est ouvert ou que la capacité d'appel est atteinte. L'[ADR 0008](0008-observabilite.md) décrit le suivi des disjoncteurs et de la disponibilité des services.

## Alternative écartée à citer à l'oral

Un délai maximal accompagné de relances systématiques ferait patienter chaque requête à nouveau pendant une panne prolongée. Le disjoncteur réduit ces tentatives et le bulkhead protège l'appelant avant même l'ouverture du circuit.
