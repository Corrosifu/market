# 0006. Ouvrir le flux SSE avec fetch-event-source

- Statut : accepté
- Date : 2026-11-28

## Contexte

L'espace interne de l'interface (étape S6) reçoit les mesures et les alertes sur `GET /v1/dashboard/stream`.
La passerelle vérifie le JWT transmis dans l'en-tête `Authorization`. L'équipe a choisi React le 28 novembre 2026
pour l'interface, sans scénario de repli.

## Options étudiées

| Option | Avantage | Limite |
|---|---|---|
| `EventSource` du navigateur | Décodage SSE et reconnexion intégrés | L'API ne permet pas de renseigner l'en-tête `Authorization` |
| `fetch` et décodeur maison | Contrôle du transport et des en-têtes | Décodage des trames et reconnexion à maintenir |
| `@microsoft/fetch-event-source` | En-têtes personnalisés, décodage SSE et contrôle de la reconnexion | Une dépendance npm à maintenir |

## Décision

Utiliser `@microsoft/fetch-event-source` dans React pour envoyer le JWT gardé en mémoire dans
`Authorization: Bearer …`. L'interface pourra traiter les statuts HTTP d'ouverture et annuler la connexion
au démontage. La passerelle relaie le flux sans tampon.

## Conséquences

L'interface gère les reprises avec attente croissante et utilise l'âge signalé par le serveur pour afficher
un flux arrêté. Le jeton reste dans l'en-tête, hors de l'URL.

## Alternative écartée à citer à l'oral

`EventSource` natif ne transmet pas l'en-tête d'autorisation requis par la passerelle.
