# 0011. Vérifier les JWT RS256 à la passerelle NGINX

- Statut : accepté
- Date : 2026-12-03

## Contexte

Market sert un catalogue public et des opérations réservées aux clients et à l'équipe interne. Les services qui exécutent ces opérations ont besoin de l'identité de l'appelant, de son rôle et, selon l'opération, de connaître le propriétaire de la ressource.

## Options étudiées

| Option | Avantages | Inconvénients |
| --- | --- | --- |
| JWT RS256 et sous-requête `auth_request` | Centralise la validation et réserve la signature au détenteur de la clé privée | Une route protégée dépend de la disponibilité du service d'authentification |
| Vérifier le jeton dans chaque service | Chaque service contrôle l'identité à sa frontière | Répartit la configuration et la validation entre les services |
| JWT avec secret de signature partagé | Configuration initiale simple | Toute instance qui vérifie le jeton dispose aussi du secret permettant de signer |

## Décision

Le service `auth` signe les JWT avec la clé privée RSA. La vérification contrôle la signature RS256 avec la clé publique et applique les contraintes de validité du jeton, dont son expiration. NGINX demande cette validation à `auth` via `auth_request` avant de relayer une route protégée. Seule une sous-requête réussie laisse passer la requête.

Sur les routes protégées, la passerelle remplace `X-User-Id` et `X-User-Role` par les valeurs renvoyées par la validation. Le service destinataire applique les droits du rôle et les restrictions de propriété selon l'[ADR 0005](0005-modele-de-roles.md).

## Conséquences

Une panne de `auth` rend les routes protégées indisponibles. Le réseau Docker interne constitue la frontière de confiance des en-têtes d'identité. Le réseau commun est conservé ; il suppose que les conteneurs qui y sont connectés sont de confiance. La clé privée doit rester dans le périmètre du service qui émet les jetons.

## Alternative écartée à citer à l'oral

La vérification dans chaque service renforcerait sa capacité à contrôler seul l'identité de l'appelant. Elle demanderait de distribuer les clés publiques et de maintenir les mêmes règles de validation dans plusieurs applications. La passerelle centralise ce contrôle et laisse les décisions d'accès aux services responsables des ressources.
