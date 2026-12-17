# Preuve : journal JSON des refus 401 et 403 de la passerelle

Mesure faite le 2026-12-16 sur la vraie configuration `gateway/nginx/` (format `refus`, événement `access_denied`), chargée dans l'image de la passerelle déjà construite (`market-gateway:latest`, nginx 1.30.8). Les services d'authentification et d'amont sont de **faux services** minimaux (`gateway/tests/fake_services.py`) : ce n'est pas le service `auth` réel.

Commande : `bash gateway/tests/journal-refus.sh` (code de sortie 0 si tout est conforme, non nul au moindre écart). Fichiers : `gateway/tests/journal-refus.sh` (scénario), `gateway/tests/verifier_journal.py` (vérification du journal), `gateway/tests/fake_services.py`.

## Dispositif

Environnement jetable, entièrement supprimé à la sortie : réseau `ec1-gw-net`, conteneurs `ec1-fake-auth` (alias `auth`), `ec1-fake-upstream` (alias `catalog`, `order`, `inventory`, `delivery`, `dashboard_api`, `minio`) et `ec1-gw-gateway`, 256 Mo chacun, mêmes capacités que dans `docker-compose.yml` pour la passerelle. Les alias de réseau remplacent toute édition de la configuration : le dossier `gateway/nginx/` est copié tel quel dans le conteneur. Rien ne rejoint le réseau de la pile ; un verrou (`mkdir`) sérialise les essais Docker.

Le faux service d'authentification répond 204 avec `X-User-Id` et `X-User-Role` pour les jetons `valide-client` (rôle `client`) et `valide-admin`, 401 pour tout le reste ; il répond 403 sur `/v1/auth/users` et `/v1/auth/roles` quand le rôle transmis par la passerelle n'est pas `admin` (comme `require_admin` du vrai service).

## Scénario et résultat réel (exécution du script)

| Requête | Jeton | Statut obtenu | Ligne de refus attendue |
|---|---|---|---|
| `GET /v1/orders/sans-jeton` | absent | 401 | oui, `user_id` et `role` vides |
| `GET /v1/orders/jeton-invalide` | invalide (aléatoire) | 401 | oui, vides |
| `GET /v1/catalog/products/jeton-invalide` | invalide | 401 | oui, vides |
| `POST /v1/catalog/products` | absent | 401 | oui, vides |
| `GET /v1/auth/users` | `valide-client` | 403 | oui, `user_id` et `role=client` renseignés |
| `POST /v1/auth/roles` | `valide-client` | 403 | oui, renseignés |
| `POST /v1/auth/login` | mauvais mot de passe (aléatoire) dans le corps | 401 | oui, vides |
| `GET /v1/catalog/products` | absent (route publique) | 200 | **aucune** (témoin) |
| `GET /v1/orders/autorise` | `valide-client` | 200 | **aucune** (témoin) |

Lignes du journal produites (sortie du script, une exécution ; `remote_addr` est l'adresse de la passerelle Docker vue depuis l'hôte) :

```json
{"time":"2026-12-16T22:04:47+00:00","event":"access_denied","status":401,"user_id":"","role":"","method":"GET","path":"/v1/orders/sans-jeton","remote_addr":"192.168.0.1","request_id":"56a0bf5d4ad1cad6b3281084ced78b7a"}
{"time":"2026-12-16T22:04:47+00:00","event":"access_denied","status":401,"user_id":"","role":"","method":"GET","path":"/v1/orders/jeton-invalide","remote_addr":"192.168.0.1","request_id":"f570c813f921355718206c639d776cc9"}
{"time":"2026-12-16T22:04:47+00:00","event":"access_denied","status":401,"user_id":"","role":"","method":"GET","path":"/v1/catalog/products/jeton-invalide","remote_addr":"192.168.0.1","request_id":"f41e06e828c112669597bfc5291e7193"}
{"time":"2026-12-16T22:04:47+00:00","event":"access_denied","status":401,"user_id":"","role":"","method":"POST","path":"/v1/catalog/products","remote_addr":"192.168.0.1","request_id":"4191ecffc8c309b872a9999d6702ad64"}
{"time":"2026-12-16T22:04:47+00:00","event":"access_denied","status":403,"user_id":"00000000-0000-4000-8000-0000000000c1","role":"client","method":"GET","path":"/v1/auth/users","remote_addr":"192.168.0.1","request_id":"9b41bda93dccbb118c3e07f4171bfa81"}
{"time":"2026-12-16T22:04:47+00:00","event":"access_denied","status":403,"user_id":"00000000-0000-4000-8000-0000000000c1","role":"client","method":"POST","path":"/v1/auth/roles","remote_addr":"192.168.0.1","request_id":"c37218ced8e9f4b5978237900e29b56e"}
{"time":"2026-12-16T22:04:47+00:00","event":"access_denied","status":401,"user_id":"","role":"","method":"POST","path":"/v1/auth/login","remote_addr":"192.168.0.1","request_id":"25a3ca9f4f0b745918b4977f4c21b46e"}
```

Verdict du script : `OK : 7 lignes de refus conformes, aucun secret dans 16 lignes de journal.`

Ce que la vérification contrôle : exactement 7 lignes de refus, ni plus ni moins, chacune avec les neuf champs attendus (`time` ISO 8601, `event`, `status` entier, `user_id`, `role`, `method`, `path`, `remote_addr` non vide, `request_id` de 32 caractères hexadécimaux, tous distincts) ; aucune ligne de refus pour les deux témoins ; le jeton invalide aléatoire, le mot de passe aléatoire, `valide-client`, `valide-admin` et les mots `Bearer` et `Authorization` n'apparaissent dans aucune ligne du journal de la passerelle (lignes `combined` incluses, sortie standard et d'erreur).

## Le test échoue quand il le doit

Deux contrôles négatifs exécutés :
- Configuration cassée volontairement (copie de `default.conf` avec `401 1;` remplacé par `401 0;` dans la table `$refus_acces`, passée par `GATEWAY_CONF_DIR`) : le script sort avec le code 1 et liste les cinq lignes 401 absentes ; seuls les deux 403 restaient journalisés.
- Journal altéré à la main (valeur secrète dans le chemin, ligne attendue absente) : `verifier_journal.py` sort avec le code 1 et signale la ligne manquante, la ligne en trop et la fuite.

Deuxième exécution complète du script juste après la première : même résultat (idempotence), aucun objet `ec1-*` restant, verrou libéré.

## Ce qui n'est PAS couvert

- **Vrai service `auth` et vrai jeton RS256** : les jetons sont de simples chaînes reconnues par un faux service. Un jeton expiré réel, signé par le vrai service, n'est pas testé ; la passerelle ne le distingue pas d'un jeton invalide (elle ne voit que le 401 de `auth_request`).
- **429** (limitation de débit) et **503** (auth indisponible) : non journalisés par le format `refus` (la table `$refus_acces` ne retient que 401 et 403) et non testés.
- **Le 403 « rôle insuffisant » vient du faux amont**, pas d'une règle de la passerelle : la passerelle n'applique aucun contrôle de rôle ; elle journalise le 403 renvoyé par le service (ici `/v1/auth/users` et `/v1/auth/roles`). Les 403 des autres services (commandes, livraison, etc.) ne sont pas exercés, ni les `limit_except ... deny all` (403 produit par nginx lui-même, sans `auth_request` préalable, donc `user_id` et `role` vides) ; ce cas n'a pas été exécuté.
- **Chemin complet journalisé** : le champ `path` vaut `$request_uri`, donc il contient la chaîne de requête. Un jeton passé dans l'URL (que la passerelle n'accepte pas comme moyen d'authentification) serait écrit dans le journal ; c'est lu dans la configuration, non exécuté. Le test n'envoie aucun secret en paramètre d'URL.
- **Corps de requête** : le mot de passe de l'essai de connexion est dans le corps ; l'absence du corps dans le journal est vérifiée sur ce seul cas.
- **Environnement réel** : image construite par compose pour la pile courante (les ressources statiques du frontend ne sont pas exercées), adresse `remote_addr` vue à travers le réseau Docker Desktop (l'adresse d'un vrai client peut différer, et derrière un proxy ce serait celle du proxy). Pas de rotation ni de collecte des journaux (Promtail, Loki, etc.) vérifiées.
- **CI** : le script n'est pas branché dans la CI ni dans `make` ; il suppose Docker, `curl`, `bash` et Python localement, et les images `market-gateway:latest` et `python:3.12-slim-bookworm` déjà présentes (surcharge par `GATEWAY_IMAGE` et `PYTHON_IMAGE`).
