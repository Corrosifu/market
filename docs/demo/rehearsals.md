# Journal des répétitions

Les dates sont des créneaux prévus. La durée provisoire vaut `0 min` jusqu'à la saisie des mesures. Après chaque passage, renseigner la date réelle, le résultat du lancement, les durées des scènes, les incidents et les liens vers les captures de repli.

## Checklist de la répétition du 8 décembre (clone propre, profil demo)

À cocher et à compléter par le présentateur. Aucune valeur ci-dessous n'est une mesure : les durées sont à relever.

**Avant de lancer**
- [ ] Docker Desktop démarré (`docker info` répond), aucun autre projet Compose ne tient les ports 8080, 9000, 27017, 3000.
- [ ] Clone neuf du dépôt public dans un dossier vide ; `.env` copié depuis `.env.example`, `ENVIRONMENT=local`.
- [ ] Mots de passe locaux renseignés ; `HIVE_DB_PASSWORD` ne contient que des lettres, des chiffres, `_` et `-`.
- [ ] Clés JWT générées une fois (`umask 077`, puis `openssl genpkey` et `openssl pkey`, voir le README).

**Lancement**
- [ ] `make up-demo`, chronométré : début `__:__`, fin `__:__`, durée `__ min` (à mesurer).
- [ ] Résultat du chargement : nombre de produits, de commandes et de livraisons annoncé par le chargeur : `__`.
- [ ] Repli utilisé si le téléchargement du jeu échoue : oui / non.

**Critères de réussite du lancement**
- [ ] La commande se termine sans erreur (code de sortie 0).
- [ ] `docker compose ps` : aucun conteneur `unhealthy` ni sorti, `hive-metastore` compris.
- [ ] Le catalogue public s'ouvre sur http://127.0.0.1:8080 avec des produits.
- [ ] Grafana, Prometheus et Jaeger répondent (3000, 9090, 16686).
- [ ] `make purge-test-data` ne supprime que la fiche de test (le stock associé reste).

**Scènes, créneaux visés par le scénario (voir `scenario.md`)**
- [ ] Scène 1, commande et compensation : visée 5 min, durée mesurée `__`.
- [ ] Scène 2, saturation et réaffectation : visée 5 min, durée mesurée `__`.
- [ ] Scène 3, panne de paiement, arrêt de Spark et reprise (panne jouée pour de bon) : visée 10 min, durée mesurée `__`.
- [ ] Total tenu dans les 20 minutes, marge de 4 minutes comprise : oui / non.
- [ ] Captures de repli faites pour chaque scène (liens ci-dessous).

**À consigner dans la section datée**
La date réelle, le temps de lancement, les durées des scènes, les incidents et leurs corrections, les liens des captures.

## Mesures préparatoires du 2026-12-15 (hors répétition)

Relevés techniques faits par le développeur sur le poste de développement, pile complète en deux instances (`core`, `data`, `stream` et `obs`). **Ce n'est pas une répétition** : aucune scène n'a été jouée ni chronométrée avec un présentateur, les durées des scènes restent à relever.

| Élément | Mesure | Source |
|---|---|---|
| Saturation d'un hub, de la commande `hub-burst` au statut `SATURATED` | 18 s (commande 7 s, puis 11 s), rafale de 270 événements sur `HUB-LOC-1` | [mesures.md](../performance/mesures.md#streaming--de-la-rafale-à-lalerte) |
| Commande confirmée par la passerelle | p50 235 ms, p95 1,79 s (20 commandes) | [mesures.md](../performance/mesures.md) |
| Lecture du catalogue jusqu'à 100 requêtes par seconde | aucune erreur, p95 316 ms | [mesures.md](../performance/mesures.md) |

Deux pièges relevés pendant ces mesures, à avoir en tête avant de répéter :

- Sans le profil `stream`, Spark ne tourne pas : la commande `hub-burst` réussit mais le hub ne passe jamais **Saturé**.
- Une seconde rafale sur un hub local déjà saturé ne déclenche aucune alerte tant que l'état d'alerte de Spark n'est pas remis à zéro. `make seed` le fait désormais pour `HUB-LOC-1` à `HUB-LOC-4` ; à lancer entre deux essais.

Non mesuré : le temps de `make up-demo` depuis un clone neuf, le temps de chaque scène avec un présentateur, l'arrêt et la reprise de Spark, la panne de paiement, la durée du `make pipeline`.

## Répétition 2026-12-08 (prévue) — à remplir par le présentateur

- Préparation prévue avec le profil demo depuis un clone propre.
- Durée provisoire de la démonstration de 0 min.
- Temps de lancement et résultat du chargement à renseigner.
- Durées et résultats des scènes, dont la panne volontaire, à renseigner.
- Incidents, corrections et supports de repli à renseigner.

## Répétition 2026-12-10 (prévue) — à remplir par le présentateur

- Profil demo prévu. Indiquer si le lancement a été réalisé depuis un clone propre.
- Durée provisoire de la démonstration de 0 min.
- Temps de lancement et résultat du chargement à renseigner.
- Durées et résultats des scènes, dont la panne volontaire, à renseigner.
- Incidents, corrections et supports de repli à renseigner.
