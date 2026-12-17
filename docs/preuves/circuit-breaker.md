# Preuve : circuit breaker (ouverture, fermeture, temps de reprise)

Mesure faite le 2026-12-16 avec l'horloge réelle (`time.perf_counter`), la vraie classe `CircuitBreaker` de `libs/market_common/market_common/resilience.py` et les valeurs par défaut du service `order` (`services/order/src/market_order/config.py` : seuil 3 échecs, réarmement 5 s, délai par appel 1 s, 3 tentatives, attente 0,1 s, bulkhead 20). La dépendance est une fausse dépendance HTTP qui tombe puis revient : ce n'est pas le service de paiement réel, et aucun conteneur n'est touché.

Commande : `uv run python -X utf8 -m scripts.preuve_circuit_breaker` ; sortie complète dans `docs/preuves/circuit-breaker-sortie.txt`. Test automatique rapide (durées réduites) : `libs/market_common/tests/test_resilience_recovery.py` (4 tests).

## Résultats (une exécution)

- Ouverture après 3 échecs réels de la dépendance (seuil), 0,203 s après la panne (les attentes entre tentatives comptent).
- Pendant l'ouverture : 210 appels refusés immédiatement par `CircuitOpenError`, 0 appel réel vers la dépendance, latence d'un refus 0,0 ms en médiane (1,2 ms au maximum).
- Demi-ouverture 4,999 s après l'ouverture (réarmement 5 s) : un seul appel d'essai part. Dans le cycle détaillé il échoue (dépendance encore en panne) et rouvre le circuit pour 5 s de plus.
- Après la reprise de la dépendance, le circuit se referme au premier essai réussi.
- Temps de reprise (reprise de la dépendance → premier succès du client), 10 cycles où la reprise tombe à des instants étalés dans la fenêtre d'ouverture : médiane 2,481 s, minimum 0,252 s, maximum 4,741 s. Il est borné par le réarmement (5 s) plus la période d'appel du client (50 ms) : maximum observé 4,741 s.
- Variante dépendance muette : le délai par appel (1 s) s'applique, trois échecs ouvrent le circuit à 3,163 s, 106 refus immédiats, fermeture à 8,187 s.

## Limites

- Fausse dépendance en processus, pas le paiement réel arrêté sur la pile : la preuve vaut pour le comportement du composant et ses durées, pas pour le réseau Docker. Un test en direct existant (`test_s2_payment_down_opens_breaker_fast`, scénario S2, pile requise) couvre la pile ; il n'a pas été relancé ici.
- Résolution de la mesure : un appel client toutes les 50 ms.
- La demi-ouverture d'un essai qui échoue en moins d'une milliseconde (connexion refusée) peut passer entre deux observations de l'état ; le test automatique utilise donc une dépendance muette dont l'essai dure 0,05 s.
- Une seule exécution du script a été enregistrée ; les valeurs varient de quelques millisecondes d'une exécution à l'autre.
