# Observabilité Market

Le profil Compose `obs` réunit les six composants ci-dessous. Les services envoient leurs traces au Collector via OTLP/HTTP et exposent leurs métriques à Prometheus sur `/metrics`. Les journaux JSON restent sur la sortie standard.

| Composant | Rôle | Ports sur le réseau Docker | Accès depuis l’hôte |
| --- | --- | --- | --- |
| Collector OpenTelemetry | Reçoit les traces des services, les transmet à Jaeger et expose ses propres métriques | 4318 (OTLP/HTTP), 8888 (métriques) | Aucun port publié |
| Jaeger | Reçoit les traces du Collector et permet de les rechercher | 4317 (OTLP/gRPC), 16686 (interface et API) | `http://127.0.0.1:16686` |
| Prometheus | Collecte les métriques et les conserve jusqu’à 7 jours, avec une limite de rétention de 512 MiB | 9090 (interface et API) | `http://127.0.0.1:9090` |
| Grafana | Affiche les tableaux de bord à partir de Prometheus et donne accès aux traces Jaeger. La consultation anonyme a le rôle Viewer | 3000 (interface et API) | `http://127.0.0.1:3000` |
| Exportateur Kafka | Expose les métriques des partitions et le retard des groupes de consommateurs via les trois brokers (`kafka:9092` en amorçage) | 9308 (métriques) | Aucun port publié |
| Exportateur NGINX | Lit `http://gateway:8081/stub_status` et expose les métriques de la passerelle | 9113 (métriques) | Aucun port publié |

## Commandes

Depuis la racine du dépôt, démarrer la pile de démonstration et vérifier la configuration et la rétention de Prometheus.

```sh
make up-demo
docker compose --profile obs ps
docker compose --profile obs logs --tail=100
docker compose --profile obs exec -T prometheus promtool check config /etc/prometheus/prometheus.yml
curl -fsS http://127.0.0.1:9090/api/v1/status/runtimeinfo
```

## Limites de la démonstration

- Le Collector OTLP, Prometheus et Jaeger fonctionnent sans authentification. Leur accès est limité au réseau interne du projet Docker et, pour les interfaces publiées de Prometheus et Jaeger, à `127.0.0.1`.
- Jaeger conserve les traces en mémoire et les perd à chaque redémarrage. L’échantillonnage des traces à 100 % est une hypothèse de démonstration.
- Grafana refuse de démarrer hors `ENVIRONMENT=local` si `GRAFANA_ADMIN_PASSWORD` est absent, vide ou vaut `change-me-local`. Le volume `grafana-data` conserve le mot de passe administrateur défini à sa première initialisation. Avant de changer d’`ENVIRONMENT`, exécuter `docker compose down -v` sur le projet concerné avec les mêmes profils qu’au démarrage. Cette commande supprime aussi les autres volumes gérés par ce projet.
- `up{job="gateway"}` reste à `1` quand NGINX est arrêté tant que Prometheus peut interroger l’exportateur. Lire `nginx_up` pour connaître l’état de NGINX.
- Les images du Collector et de l’exportateur NGINX n’ont ni shell ni client HTTP : leur sonde de santé Compose vérifie seulement que le binaire démarre (validation de la configuration pour le Collector, version pour l’exportateur). L’état réel du service se lit dans Prometheus (`up`).
