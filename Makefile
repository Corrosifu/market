.PHONY: help test lint up up-demo purge-test-data seed down fetch-data load-demo pipeline demo-orders demo-traffic demo-promotions ha-check

# Force UTF-8 partout : sous Windows, Python lit sinon les fichiers français en cp1252 (échec du test OpenAPI du paiement).
export PYTHONUTF8 := 1

help:  ## Affiche les commandes
	@grep -E '^[a-z-]+:.*##' Makefile | sed 's/:.*##/ :/'

test:  ## Tous les tests hors pile démarrée
	uv run --frozen pytest -m "not live"

lint:  ## ruff
	uv run --frozen ruff check .

up:  ## Pile minimale et calcul temps réel (profils core et stream)
	docker compose --profile core --profile stream up -d --wait

seed:  ## Rétablit les comptes, produits, stocks et hubs de départ (pile démarrée)
	sh scripts/seed.sh

PROFILE ?= ci

up-demo:  ## Démarre la pile complète, charge le jeu de démonstration et initialise les fixtures locales
	docker compose --profile core --profile data --profile stream --profile obs up -d --wait
	python3 -m data.demo up-demo
	$(MAKE) seed

purge-test-data:  ## Supprime uniquement la fiche de test du catalogue interne (catalogue local), affiche ses identifiants ; le stock associé reste dans inventory
	@docker compose exec -T catalog sh -c 'test "$$ENVIRONMENT" = local || { echo "Purge réservée au catalogue local." >&2; exit 1; }'
	@docker compose exec -T mongo mongosh --quiet --eval "$$(cat data/demo/purge-test-data.js)"

fetch-data:  ## Télécharge le jeu de démonstration et vérifie son empreinte SHA-256
	python3 -m data.demo fetch

load-demo:  ## Charge le jeu de démonstration (catalogue, commandes, stock, livraisons) : PROFILE=ci ou demo (pile démarrée)
	python3 -m data.demo load --profile "$(PROFILE)"

demo-promotions: DAYS ?= 14
demo-promotions:  ## Applique les remises de démonstration de data/demo/showcase.json (DAYS jours, idempotent)
	python3 -m data.demo promotions --days "$(DAYS)"

ha-check:  ## Démontre la tolérance à la panne d'une instance du catalogue (pile core démarrée)
	python3 scripts/ops/ha_check.py

kafka-ha-check:  ## Démontre la perte d'un broker Kafka sans perte de message (pile core démarrée)
	python3 scripts/ops/kafka_ha_check.py

demo-orders: COUNT ?= 40
demo-orders: override export ENVIRONMENT := local
demo-orders:  ## Passe des commandes de démonstration via la gateway locale (COUNT)
	python3 -m data.demo orders --count "$(COUNT)"

STAGES ?= raw staging curated consumption catalog

pipeline: export STAGES := $(STAGES)
# Avec la valeur par défaut de STAGES, un échec de l'étape catalog (facultative) est signalé sans invalider
# les données Delta déjà écrites ; demandée explicitement, cette étape reste fatale.
pipeline: export CATALOG_OPTIONAL := $(if $(filter default file,$(origin STAGES)),1,0)
pipeline:  ## Exécute les étapes du lakehouse dans l'ordre de STAGES (Hive ne démarre que pour l'étape catalog)
	@set -eu; \
	for stage in $$STAGES; do \
	  case "$$stage" in raw|staging|curated|consumption|catalog) ;; *) echo "étape inconnue : $$stage" >&2; exit 2 ;; esac; \
	done; \
	docker compose --profile data up -d --wait minio; \
	for stage in $$STAGES; do \
	  if [ "$$stage" = catalog ]; then \
	    if docker compose --profile core --profile data config --services | grep -qx hive-metastore; then \
	      docker compose --profile core --profile data up -d --wait hive-metastore \
	        && docker compose --profile core --profile data run --rm -T batch python -m market_batch catalog \
	        || { [ "$$CATALOG_OPTIONAL" = 1 ] && echo "ATTENTION : l'étape catalog a échoué ; les étapes de données précédentes ont réussi." >&2; }; \
	    else \
	      docker compose --profile data run --rm -T batch python -m market_batch catalog; \
	    fi; \
	  else \
	    docker compose --profile data run --rm -T batch python -m market_batch "$$stage"; \
	  fi; \
	done

demo-traffic: ORDERS ?= 6
demo-traffic: READS ?= 4
demo-traffic: FAILURES ?= 0.2
demo-traffic: EVENTS_EVERY ?= 30
demo-traffic: BURST_AFTER ?= 0
demo-traffic: override export ENVIRONMENT := local
demo-traffic:  ## Trafic continu pour la démo jusqu'à Ctrl+C (ORDERS par minute, 0 les coupe ; READS par seconde ; BURST_AFTER s)
	$(DEMO_PYTHON) -m data.demo traffic --orders-per-minute "$(ORDERS)" --reads-per-second "$(READS)" --failure-share "$(FAILURES)" --events-every "$(EVENTS_EVERY)" --burst-after "$(BURST_AFTER)"

down:  ## Arrête la pile
	docker compose --profile core --profile data --profile stream --profile obs down
