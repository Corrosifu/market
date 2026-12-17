# Essai en direct de la saturation d'un hub (`hub-burst`) sur la pile de démonstration

Exécuté le 2026-12-17 à 10:02 (heure de Paris), pile complète relancée le matin même (Docker Desktop redémarré, conteneurs relancés par `docker start`). Sorties brutes : [hub-burst-sortie-brute.txt](hub-burst-sortie-brute.txt) et [hub-burst-etat-apres.txt](hub-burst-etat-apres.txt).

Commande : `docker compose run --rm simulator --scenario hub-burst --hub HUB-LOC-3 --capacity 300 --occupancy 0.95` (une seule fois). Spark Structured Streaming tournait (`market-spark-streaming-1`, healthy).

| Étape | Mesure |
|---|---|
| État avant | `HUB-LOC-3` : `OPEN`, 0/300, 0 alerte |
| Commande | 285 événements publiés (0 doublon, 0 ignoré), terminée en 6 s |
| Alerte enregistrée | `delivery.processed_alerts` : 1 ligne (`event_id` 95efdc71-…) à 09:02:26 UTC |
| Statut observé | `SATURATED` vu à 10:02:27 (sondage toutes les 3 s), soit environ 15 s après le lancement de la commande |
| Fenêtre Spark | `hub_occupancy_window` : 285/300 (95 %), `saturated = t`, fenêtre 09:00–09:05 UTC |
| Flux | lag Kafka 0 ; débit d'entrée mesuré 20 357 lignes/s au dernier lot |

Seuil de saturation : 90 % (**hypothèse**, configurable) ; fenêtre de 5 minutes et watermark de 10 minutes (**hypothèses**).

## Constat important (limite)
La saturation est décidée par Spark d'après la **présence** mesurée dans le flux d'événements ; le compteur de places du service delivery (`hub_occupancy.occupied`) reste à 0 après la rafale (pas d'expédition réelle sur ce hub). Conséquence : la réouverture automatique ajoutée dans le code (`release_place`, sous 80 %) n'a aucun effet sur un hub saturé par une rafale simulée : aucune expédition n'est à libérer. Le hub `HUB-LOC-3` reste donc `SATURATED` après l'essai ; seul le semis (`seed`) le remet à `OPEN`. De plus, la pile en cours d'exécution utilise les images construites avant ce correctif.

## Non vérifié lors de cet essai
Réaffectation d'un colis vers un autre hub, révision de promesses (aucune expédition sur ce hub), affichage dans l'interface (onglets Logistique et Vue d'ensemble), seconde rafale pour démontrer l'idempotence sur la pile réelle (couverte seulement par le test Spark du lot précédent).

---

# Second essai : hub déjà occupé (`HUB-LOC-1`, 142/300 de places réelles)

Exécuté le 2026-12-17 à 10:06 (Paris), après avoir remis `HUB-LOC-3` à `OPEN` à la main (mise à jour SQL de `delivery.hub_occupancy.status` et de `realtime.hub_alert_state.saturated`, non versionnée). Sorties : [hub-burst-loc1-sortie-brute.txt](hub-burst-loc1-sortie-brute.txt), [hub-burst-loc1-etat-apres.txt](hub-burst-loc1-etat-apres.txt). Commande : `... --hub HUB-LOC-1 --capacity 300 --occupancy 0.95`.

| Étape | Mesure |
|---|---|
| État avant | `OPEN`, 142/300 places réelles, 141 expéditions non terminales, état d'alerte Spark `saturated=f`, 2 alertes anciennes |
| Commande | 285 événements publiés (0 doublon), lancée à 10:06:14 |
| Statut observé | `SATURATED` à 10:06:22 (≈ 8 s après la commande), alerte n° 3 enregistrée à 09:06:20 UTC |
| Fenêtre Spark | 285/300 (95 %), `saturated=t`, fenêtre 09:05–09:10 UTC |
| Promesses | 141 expéditions du hub ont reçu une nouvelle version de promesse `HUB_SATURATED` à 09:06:20 UTC (141 lignes, 141 expéditions distinctes, même instant) |

Observation sur les promesses : pour l'exemple relevé, la version 2 (`HUB_SATURATED`) a les mêmes bornes `promised_from` / `promised_to` que la version 1 (`INITIAL`) ; la révision enregistre la cause et la version, elle ne décale pas les dates. À présenter comme tel, pas comme un report de livraison.
Le compteur de places de delivery (142) ne bouge pas : il mesure les places prises à l'affectation, pas la présence mesurée par Spark. Ici le hub avait de vraies expéditions : la réouverture automatique codée compare le compteur de delivery (142 sur 300, soit 47 %, déjà sous 80 %) : elle rouvrirait donc le hub dès la première expédition livrée, alors que Spark mesure encore 95 % et ne relancerait pas d'alerte tant que son état n'est pas remis à zéro. L'hystérésis ne protège que le compteur de delivery, pas la mesure Spark. De plus, la pile en cours d'exécution utilise encore les images précédentes, donc elle n'a pas été exercée sur la pile.

Limites : l'interface (Logistique, Vue d'ensemble) et la réaffectation d'un nouveau colis n'ont pas été vérifiées lors de cet essai. `HUB-LOC-1` reste `SATURATED` à l'issue.
