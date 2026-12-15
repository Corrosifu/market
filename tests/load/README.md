# Smoke k6

Le scénario passe trois fois par la passerelle Market, avec un utilisateur virtuel. À chaque parcours, il consulte le catalogue, se connecte avec un compte acheteur et commande une unité. Il vérifie que l’API confirme la commande et utilise une clé d’idempotence distincte pour chaque achat.

## Lancement

Démarrer une pile de test avec `make up` et charger les comptes, le catalogue et le stock de test avec `make seed`. Les commandes créées consomment du stock et restent dans la base. Utiliser une pile et des données réservées aux essais.

Fournir `K6_EMAIL` et `K6_PASSWORD` dans l’environnement du terminal ou du job d’intégration, à partir de la configuration de test. Par défaut, le scénario répartit les achats entre les produits en stock parmi les 50 premiers du catalogue. Pour cibler un produit de test précis, définir `K6_SKU` avec un SKU disposant d’au moins trois unités.

Depuis la racine du dépôt, sur le réseau Docker de la pile, lancer l’image épinglée à la version `1.6.1` avec PowerShell ou Bash.

```sh
docker run --rm --network market_default --mount "type=bind,source=$PWD/tests/load,target=/tests/load,readonly" -e K6_EMAIL -e K6_PASSWORD -e K6_SKU -e K6_BASE_URL grafana/k6:1.6.1 run /tests/load/smoke.js
```

Adapter `market_default` au nom du réseau du projet Compose. `K6_BASE_URL` vaut `http://gateway` par défaut. La définir si la passerelle est accessible à une autre adresse depuis le conteneur k6.

## Seuils

- Taux d’échec HTTP inférieur à 1 % et 100 % des contrôles réussis.
- p95 inférieur à 750 ms pour le catalogue, et à 2 000 ms pour la connexion (hachage du mot de passe) et la commande.
- Trois parcours exécutés.

k6 renvoie un code de sortie non nul si un seuil est franchi. Ces seuils servent au smoke test, avec une commande qui traverse plusieurs services.

## Tests du scénario

`node --test tests/load/smoke.test.cjs` exécute le même conteneur k6 contre un serveur HTTP simulé. Docker et Node.js suffisent. Le test utilise `host.docker.internal` pour joindre le serveur lancé par Node.js.

## Mesure de débit et de latence

`mesure.js` enchaîne trois scénarios (catalogue REST jusqu'à 100 requêtes par seconde, catalogue GraphQL, commandes dont un tiers avec refus de paiement simulé). Même commande que le smoke test, avec `/tests/load/mesure.js`. Les commandes consomment du stock de `SKU-DEMO-1` : relancer `make seed` ensuite. Résultats et limites : [docs/performance/mesures.md](../../docs/performance/mesures.md).
