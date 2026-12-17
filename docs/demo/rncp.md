# Démonstration du titre RNCP — Bloc 1, architecture de données

Démonstration longue, organisée par compétence (C1.1 à C2.4 de la fiche d’épreuve). Chaque section se suffit à elle-même : choisir l’ordre selon les questions du jury, ou dérouler dans l’ordre ci-dessous (environ 55 minutes). Chaque section donne ce qu’on montre, ce qu’on dit, et la preuve (décision d’architecture, test, mesure) à citer si le jury demande « comment le savez-vous ? ».

Pendant toute la démonstration, `make demo-traffic` tourne dans un terminal à part (voir le [générateur de trafic](soutenance-5min.md#générateur-de-trafic)) : les courbes de supervision bougent en continu.

## Conformité à la fiche d’épreuve (Bloc 1, EC1)

La fiche fixe une soutenance **collective** de 30 minutes, avec une note individualisée : **10 minutes de présentation**, **15 minutes d’échange avec le jury**, 5 minutes de délibération. La démonstration s’appuie sur un support écrit et doit montrer les caractéristiques d’une solution de construction-supervision et de développement d’une architecture de données, puis permettre au jury de vérifier que les candidats comprennent les concepts utilisés.

Ce guide de 55 minutes n’est donc pas à dérouler en entier : il sert de réserve pour les 15 minutes d’échange.

| Moment de la fiche | Ce qu’on fait | Support |
|---|---|---|
| Présentation (10 min) | La [démonstration de 5 minutes](soutenance-5min.md), puis 5 minutes sur le support écrit : architecture, six livrables ci-dessous, limites assumées | Démo 5 min, schéma de `stack-figee.md` |
| Échange (15 min) | Le jury choisit une compétence ; on rejoue la section correspondante de ce guide (1 à 2 sections complètes) | Ce guide, section par section |
| Note individualisée | Chacun présente et répond sur ses propres compétences : répartir à l’avance (voir `rehearsals.md`) | Tableau de répartition, à compléter par l’équipe |

Les six livrables que le dossier écrit doit concevoir et démontrer, et où ils sont montrés :

| Livrable de la fiche | Section de ce guide | Compétence |
|---|---|---|
| Base relationnelle pour les données structurées | C1.1 | C1.1 |
| Base non relationnelle pour les données semi-structurées et non structurées | C1.2 (attributs par catégorie, photos dans MinIO) | C1.2 |
| Data Lake intégrant des sources multivariées, avec exigences de sécurité | C1.3 et C2.3 (sources : événements Kafka, paquet de démonstration, photos ; pseudonymisation, clé hors dépôt, rôles) | C1.3 |
| Système distribué pour le traitement en temps réel | C2.2 | C2.2 |
| Pipelines optimisés pour transformer et stocker des données multidimensionnelles | C2.3 et C2.4 (agrégats de `consumption` par hub, jour et provenance) | C2.3, C2.4 |
| Infrastructure scalable et résiliente | C1.4 | C1.4 |

La compétence C2.1 (API) est démontrée dans sa section ; elle n’a pas de livrable propre dans la fiche.

## Préparation

1. Pile complète démarrée (`core`, `data`, `stream` et `obs`), [lancement à froid](scenario.md#checklist-de-lancement-à-froid) fait, puis `make seed`.
2. Terminal 1 : `make demo-traffic`. Terminal 2 : commandes de la démonstration, à la racine du dépôt, avec les autorisations d’API préparées comme dans la [checklist](scenario.md#checklist-de-lancement-à-froid) (`$base`, `$customer`, `$internal`).
3. Onglets : [phileas](http://127.0.0.1:8080) (client), [espace interne](http://127.0.0.1:8080/#/interne) (`admin@market.test`), [Grafana](http://127.0.0.1:3000), [Jaeger](http://127.0.0.1:16686), [console MinIO](http://127.0.0.1:9001).

| Compétence | Durée | Ce que le jury voit |
|---|---:|---|
| Introduction | 3 min | Architecture et parcours d’une commande |
| C1.1 Base relationnelle | 7 min | Schémas par service, contraintes, rôles, plans de requête |
| C1.2 Base non relationnelle | 6 min | Catalogue MongoDB, schéma par catégorie, GraphQL |
| C1.3 Data Lake | 8 min | Zones Delta, qualité, quarantaine, pseudonymisation |
| C1.4 Scalabilité et résilience | 8 min | Deux instances, disjoncteur, alertes |
| C2.1 API | 7 min | REST et GraphQL, JWT, rôles, administration des comptes |
| C2.2 Streaming | 8 min | Saturation de hub, arrêt et reprise de Spark |
| C2.3 Transformation | 4 min | Sources multiples vers staging et curated |
| C2.4 Performance des pipelines | 4 min | Supervision, index, DataLoader, ingestion incrémentale |

## Introduction (3 minutes)

Montrer le schéma de `docs/architecture/stack-figee.md`. À dire : sept microservices FastAPI derrière une gateway NGINX ; PostgreSQL avec un schéma par service et MongoDB pour le catalogue ; Kafka transporte les événements, Spark Structured Streaming calcule l’occupation des hubs ; un lakehouse Delta sur MinIO historise et contrôle ; Prometheus, Grafana et Jaeger supervisent. Le tout démarre par une seule commande et passe la CI à chaque commit.

Passer une commande sur phileas (**Casque sans fil** → panier → **Valider la commande**) et montrer **Confirmée** avec son hub : ce fil sert d’exemple dans les sections suivantes.

## C1.1 — Base de données relationnelle (7 minutes)

1. Un schéma et un rôle par service, dans une seule instance PostgreSQL :

   ```powershell
   docker compose exec -T postgres psql -U postgres -d market -c "\dn"
   docker compose exec -T postgres psql -U postgres -d market -c "\d inventory.stock"
   ```

   Montrer les contraintes `CHECK` `stock_available_nonnegative` et `stock_reserved_nonnegative` : la base refuse un stock négatif, quel que soit le code appelant.
2. Montrer la commande passée en introduction dans `orders.orders`, et sa saga (outbox et clé d’idempotence) : une même requête rejouée avec la même clé ne crée pas une seconde commande.
3. Ouvrir `docs/database/explain-delivery.md` : plans mesurés avec et sans les index de la livraison, sur 100 000 expéditions.

**Preuves à citer** : dictionnaire de données (`docs/architecture/data-dictionary.md`), ADR 0020 (pourquoi PostgreSQL), ADR 0010 (saga et idempotence), affectation d’un hub atomique en SQL (ADR 0002 et 0003).

## C1.2 — Base non relationnelle (6 minutes)

1. Le catalogue est dans MongoDB : un produit porte des attributs propres à sa catégorie, contrôlés par un JSON Schema par catégorie.

   ```powershell
   docker compose exec -T mongo mongosh --quiet market --eval "db.products.findOne({}, {title: 1, category: 1, attributes: 1, status: 1})"
   ```

2. Dans l’espace interne avec `catalog_manager@market.test`, **Catalogue** → **Nouveau produit** : choisir une catégorie et montrer que le formulaire change d’attributs. Une valeur hors schéma est refusée.
3. Les photos sont des objets dans MinIO (compartiment `product-images`), servis par la gateway (ADR 0007).

**Preuves à citer** : schémas dans `services/catalog/schemas`, ADR 0007, ADR 0021 (pourquoi MongoDB pour le catalogue), recherche plein texte du catalogue (titre contenant l’expression d’abord).

## C1.3 — Data Lake (8 minutes)

1. Lancer les étapes du lakehouse et montrer les zones dans la [console MinIO](http://127.0.0.1:9001) : `raw`, `staging`, `curated`, `consumption`, au format Delta.

   ```powershell
   make pipeline
   ```

2. Pseudonymisation dès staging : l’identifiant client est remplacé par un HMAC-SHA256 ; la clé reste hors dépôt, hors tables et hors journaux. Dire « pseudonymisé », jamais « anonyme ».
3. Qualité : les règles de `data/quality/rules.yaml` envoient les rejets dans `staging/_quarantine/<table>` avec le nom de la règle ; `quality_report` compte les lignes contrôlées et rejetées.
4. Catalogue des tables : dictionnaire Markdown généré et Hive Metastore.

**Preuves à citer** : `docs/architecture/lakehouse.md`, ADR 0004 (lakehouse Delta), tests de la qualité et du batch exécutés par la CI.

## C1.4 — Infrastructure scalable et résiliente (8 minutes)

1. **Deux instances par service** : `make ha-check` montre, pour chaque service, la répartition des requêtes entre les deux instances et l’absence d’erreur après l’arrêt de l’une d’elles. Version courte : `docker stop market-catalog-1`, naviguer sur phileas, puis `docker start market-catalog-1`.
2. **Disjoncteur** : arrêter le stock, passer quelques commandes, montrer la réponse 503 immédiate et l’état ouvert du disjoncteur dans Grafana (**Services** → **État des disjoncteurs**), puis relancer.

   ```powershell
   docker compose stop inventory
   # quelques commandes depuis phileas, puis :
   docker compose start inventory
   ```

3. **Alertes** : arrêter `payment` et montrer l’alerte **Service injoignable** dans Grafana ([scène 3](scenario.md#arrêter-puis-relancer-le-paiement)).
4. Limites à annoncer : bases, Kafka et MinIO restent en instance unique sur ce poste ; la cible (trois brokers, réplique PostgreSQL, ensemble de réplication MongoDB, Kubernetes) est décrite dans l’ADR 0018, non réalisée.

**Preuves à citer** : ADR 0009 (timeout, retry, disjoncteur, bulkhead), ADR 0018, `make ha-check`.

## C2.1 — API (7 minutes)

1. **REST et OpenAPI** : contrats versionnés dans `contracts/openapi/`, toutes les routes sous `/v1` ; des tests comparent les contrats au code (auth, catalogue, livraison, dashboard).
2. **GraphQL** : `contracts/graphql/catalog.graphql`, lectures composées avec DataLoader ([déroulé](s6.md#créer-modifier-et-retrouver-un-produit-en-graphql)).
3. **Sécurité** : JWT RS256 vérifié par la gateway (`auth_request`), rôles appliqués par chaque service. Dans l’espace interne, **Accès et rôles** montre la matrice ; un compte `analyst` voit l’onglet **Accès et rôles** verrouillé.
4. **Administration des comptes** : créer un utilisateur et changer son rôle par l’API (`POST /v1/auth/users`, `POST /v1/auth/roles`), refusé sans jeton (401) et pour un non-administrateur (403).

**Preuves à citer** : ADR 0011 (JWT et `auth_request`), ADR 0012 (GraphQL et rôles), ADR 0005 (modèle de rôles), ADR 0019 (gRPC écarté).

## C2.2 — Système distribué en streaming (8 minutes)

1. **Saturation** : [scène 2](scenario.md#scène-2--saturation-et-réaffectation-dun-colis-5-minutes). La rafale de `hub-burst` passe par Kafka ; Spark calcule l’occupation par fenêtre de 5 minutes avec un watermark de 10 minutes (**hypothèses** configurables) ; au-delà de 90 %, le hub est écarté des nouvelles affectations.
2. **Panne et reprise de Spark** : [scène 3](scenario.md#arrêter-puis-relancer-spark-streaming). Spark arrêté, 50 événements distincts publiés avec des copies, Spark relancé : exactement 50 ingérés. Le checkpoint reprend la lecture, l’écriture idempotente par `event_id` dédoublonne. Ne pas dire « exactly-once » sans expliquer ce mécanisme.

**Preuves à citer** : ADR 0002 et 0003, test de reprise de Spark après arrêt.

## C2.3 — Transformer des données de sources différentes (4 minutes)

1. Deux sources arrivent dans `raw` : les événements Kafka de la plateforme et le paquet de démonstration (ZIP vérifié par empreinte). Staging les met au même format, curated les fusionne par `MERGE` avec priorité à la plateforme en cas de collision.
2. Montrer une table curated et la quarantaine associée.
3. Données multidimensionnelles : la table `consumption.hub_daily_stats` agrège par trois axes (hub, jour, provenance des données), ce qui permet de lire l’activité d’un hub jour par jour et de séparer le réel du jeu de démonstration.

**Preuves à citer** : `docs/architecture/lakehouse.md` (tables et rejeu), ADR 0001 (jeu de démonstration).

## C2.4 — Optimiser la performance des pipelines (4 minutes)

1. Onglet **Observabilité** de l’espace interne : débit, latence p95 comparée à son objectif, retard des consommateurs Kafka et débit de Spark, alimentés par le générateur depuis le début de la démonstration.
2. Ingestion incrémentale : le batch reprend Kafka à `max(offset) + 1` par partition, sans relire l’historique ; le `MERGE` n’insère que les nouvelles lignes.
3. Lectures : index de la livraison mesurés (C1.1), DataLoader pour regrouper les lectures GraphQL (C2.1), bulkhead pour borner la concurrence vers une dépendance.

**Preuves à citer** : [mesures de débit, de latence et d’index MongoDB avant/après](../performance/mesures.md) (k6, 15 décembre ; index, 16 décembre), `docs/architecture/observabilite.md`, ADR 0008 (observabilité), `docs/database/explain-delivery.md`.

## Clôture et limites assumées

Rappeler ce qui n’est pas démontré : haute disponibilité de l’infrastructure (ADR 0018), une saga complète pendant la panne d’une instance (non testée), les trois brokers Kafka partagent la même machine. Renvoyer vers `docs/adr/0015-coupes-de-perimetre.md` pour les coupes de périmètre.

Après la démonstration : Ctrl+C sur le générateur, relancer tout service arrêté, puis `make seed`.
