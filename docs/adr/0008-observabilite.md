# 0008. Observabilité de Market

- Statut : acceptée
- Date : 2026-12-02

## Contexte

La soutenance doit permettre de suivre une commande entre services, de retrouver ses journaux et de voir une panne puis la reprise du traitement temps réel. Les mesures doivent rester consultables lorsqu’un composant s’arrête.

## Options étudiées

| Option | Avantages | Inconvénients |
|---|---|---|
| Garder NGINX avec un exportateur Prometheus | Conserve le routage et la vérification des jetons en place | Demande un exportateur et une mesure propre à NGINX |
| Remplacer NGINX par Traefik | Fournit des métriques intégrées | Demande de refaire et de vérifier le routage et l’accès |
| Exposer les métriques avec `prometheus-client` | Noms lisibles et stables, collecte directe | Les bibliothèques de traces et de métriques sont distinctes |
| Envoyer aussi les métriques en OTLP au Collector | Un protocole commun aux traces et aux métriques | Conversion des métriques vers Prometheus, avec davantage de points à diagnostiquer |
| Provisionner les alertes dans Grafana | Règles reproductibles et consultables avec les tableaux de bord | Les alertes restent dans Grafana |
| Ajouter Alertmanager | Routage, regroupement et envoi de notifications | Composant supplémentaire à configurer et à exploiter |

## Décision

- Les services instrumentent les requêtes avec OpenTelemetry et envoient les traces en OTLP/HTTP au Collector, qui les transmet à Jaeger. NGINX transmet `traceparent` et garde son rôle de passerelle. Les appels HTTP propagent l’identifiant entre `order`, `inventory` et `payment`. Dans les journaux JSON, le champ `trace_id` d’une requête reprend l’identifiant OpenTelemetry sur 32 caractères hexadécimaux.
- Prometheus lit directement `GET /metrics` dans les services via `prometheus-client`. Cet écart assumé avec l’option « métriques par OTLP » conserve les noms du contrat et évite une conversion OTLP vers Prometheus à diagnostiquer. Le Collector transmet les traces et expose ses propres mesures. Les points d’accès `/metrics` des services sont internes au réseau Docker, sans authentification et hors OpenAPI. La passerelle renvoie 404 sur `/metrics`.
- Grafana affiche les tableaux de bord et évalue ses règles d’alerte chargées depuis des fichiers versionnés. Pour chaque cible, `up=1` donne **OK** et `up=0` donne **Dégradé**. Pour la passerelle, `up{job="gateway"}` mesure la disponibilité de l’exportateur et `nginx_up` celle de NGINX. L’état des disjoncteurs indique séparément quelles dépendances sont en difficulté.
- Pour chaque partition, Prometheus calcule le retard de Spark à partir de l’offset courant de Kafka et du dernier offset traité sur une heure. Après un premier lot non vide, le calcul reste disponible pendant l’arrêt de Spark tant que le dernier échantillon de la partition est dans cette fenêtre.

## Conséquences

Les règles sont évaluées toutes les 10 secondes. Leurs paramètres sont des hypothèses de démonstration définies dans la configuration des alertes.

| Alerte | Condition et durée |
|---|---|
| Service injoignable | Cible injoignable pendant 30 s (**hypothèse**) |
| Disjoncteur ouvert | Disjoncteur ouvert pendant 10 s (**hypothèse**) |
| Retard du traitement Spark | Plus de 1 000 messages de retard sur une partition pendant 1 minute (**hypothèse**) |
| Latence HTTP élevée | p95 au-dessus de 1 s pendant 2 minutes, hors flux SSE (**hypothèse**) |
| NGINX arrêté | `nginx_up=0` dès la première évaluation positive |

- Le Collector, Prometheus et Jaeger sont accessibles sans authentification sur le réseau Docker interne. Les interfaces de Prometheus et Jaeger accessibles depuis l’hôte sont liées à `127.0.0.1`.
- Jaeger stocke les traces en mémoire (**hypothèse** de démonstration) et les perd au redémarrage. L’échantillonnage à 100 % est une **hypothèse** de démonstration.
- La propagation des traces s’arrête aux échanges HTTP. Les consommateurs Kafka gardent leurs propres `trace_id`.
- Les alertes restent consultables dans Grafana, sans notification externe.
- Grafana accepte un lecteur anonyme en lecture seule et un compte administrateur de démonstration dont le mot de passe local par défaut est factice ; hors `ENVIRONMENT=local`, il refuse de démarrer avec un mot de passe vide ou par défaut.
- Les images du Collector et de l’exportateur NGINX n’ont ni shell ni client HTTP : leur sonde de santé Compose vérifie seulement que le binaire démarre. L’état réel se lit dans Prometheus (`up`).
- Les traces gardent le chemin des requêtes (utile pour retrouver une commande) mais jamais la chaîne de requête ; les métriques et les journaux n’ont que la route modèle.
- Le durcissement des conteneurs (capacités retirées, pas de nouveaux privilèges) couvre les services applicatifs, la passerelle, Spark et l’observabilité ; le simulateur, les jobs par lots et les images de bases de données, `read_only` et l’analyse d’images relèvent de l’étape de durcissement finale.

## Alternative écartée à citer à l’oral

Traefik aurait demandé de migrer les règles de la passerelle. Alertmanager aurait ajouté un composant pour des notifications hors Grafana. Les métriques par OTLP auraient ajouté une conversion entre leur émission et leur collecte. Le profil de démonstration s’appuie sur NGINX, la collecte directe de Prometheus et les alertes intégrées à Grafana.
