# 0019. gRPC écarté pour les API et les appels entre services

- Statut : accepté
- Date : 2026-12-13

## Contexte

Market expose du REST (FastAPI, contrats OpenAPI vérifiés par Schemathesis) et du GraphQL (Strawberry) au catalogue ; les événements passent par Kafka. Les appels synchrones entre services (`order` vers `catalog`, `inventory` et `payment`) sont en HTTP, bornés par des délais, des relances et un disjoncteur ([ADR 0009](0009-resilience-des-appels-http.md)). La question : faut-il ajouter gRPC ?

## Options étudiées

| Option | Avantages | Inconvénients |
|---|---|---|
| A. Rester en REST, GraphQL et Kafka | Navigateur compatible sans passerelle ; contrats déjà testés ; outillage et lecture simples ; aucun changement après le gel du code du 13 décembre | Messages JSON plus lourds ; pas de contrat typé partagé entre services |
| B. gRPC pour les appels internes seulement (`order` vers `catalog`, `inventory`, `payment`) | Contrat typé (Protobuf), HTTP/2, délais par appel, gain de performance probable | Modifie quatre services, la génération de code, les tests et la CI ; HTTP/2 à vérifier dans la chaîne ; mémoire du poste déjà saturée ; aucune mesure ne montre que HTTP limite aujourd'hui |
| C. gRPC pour les API publiques | Uniforme | Le navigateur ne parle pas gRPC sans passerelle (gRPC-Web) : surcoût sans bénéfice pour l'interface phileas |

## Décision

Option A. gRPC n'est pas ajouté.

- Aucun critère d'évaluation du projet ne l'exige, et le gain attendu porte sur la performance, non sur une fonctionnalité.
- Les appels internes sont déjà bornés et isolés ; la saga repose sur des appels idempotents et un outbox ([ADR 0010](0010-saga-et-idempotence.md)), pas sur la vitesse d'un appel.
- Le changement toucherait tous les services après le gel du code, avec un risque de régression sans mesure qui le justifie.

## Conséquences

- Les contrats restent décrits par OpenAPI et par le schéma GraphQL ; la compatibilité est vérifiée par la CI.
- Évolution possible, non réalisée : si des mesures de charge (k6) montrent que les appels internes limitent le débit, passer ces seuls appels en gRPC, derrière un drapeau de configuration, en gardant REST pour les API publiques et GraphQL pour l'interface.
- Ne pas présenter gRPC comme une fonctionnalité de Market.

## Alternatives écartées

« Pourquoi ne pas passer les appels internes en gRPC ? » Parce que le gain attendu porte sur la performance, qu'aucune mesure ne montre que HTTP limite aujourd'hui, et que le changement toucherait quatre services, la CI et la gateway après le gel du code (option B). gRPC pour les API publiques est écarté, faute de compatibilité navigateur sans passerelle (option C).
