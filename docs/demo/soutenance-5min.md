# Démonstration courte (5 minutes)

Un seul fil, sans détour : une commande, une saturation de hub, la panne d’une instance, puis la supervision qui montre tout ce qui vient de se passer. Pendant ce temps, le [générateur de trafic](#générateur-de-trafic) fait vivre la plateforme : les courbes bougent même quand on parle.

Le [scénario complet](scenario.md) (20 minutes) et la [démonstration du titre RNCP](rncp.md) reprennent chaque point en détail.

## Avant de partager l’écran (10 minutes avant)

1. Pile complète démarrée (`core`, `data`, `stream` et `obs` : sans `stream`, Spark ne tourne pas et le hub ne passe jamais **Saturé**), [lancement à froid](scenario.md#checklist-de-lancement-à-froid) fait. Lancer `make seed` : il rétablit le stock des fixtures et vide l’occupation des hubs locaux (`HUB-LOC-1` à `HUB-LOC-4`), y compris l’état d’alerte de Spark. Sans cela, une seconde rafale sur un hub déjà saturé ne déclenche aucune alerte.
2. Dans un terminal à part, lancer le générateur et le laisser tourner jusqu’à la fin :

   ```powershell
   make demo-traffic
   ```

3. Ouvrir quatre onglets, dans cet ordre :
   - [phileas](http://127.0.0.1:8080), connecté avec `customer@market.test` (profil de navigateur client) ;
   - [l’espace interne](http://127.0.0.1:8080/#/interne), connecté avec `admin@market.test`, onglet **Vue d’ensemble** ;
   - le même espace interne, onglet **Observabilité**, fenêtre **15 min** ;
   - un terminal PowerShell à la racine du dépôt.
4. Attendre deux minutes de trafic : les courbes de l’onglet **Observabilité** sont alors remplies.

## Déroulé

| Temps | Ce qu’on montre | Compétences |
|---|---|---|
| 0:00–0:20 | Une phrase de contexte | — |
| 0:20–1:20 | Commande d’un client | C1.1, C2.1 |
| 1:20–2:40 | Saturation d’un hub en temps réel | C2.2, C2.3 |
| 2:40–3:40 | Panne d’une instance sans interruption | C1.4 |
| 3:40–4:40 | Supervision de ce qui vient de se passer | C1.4, C2.4 |
| 4:40–5:00 | Conclusion | — |

**0:00 — Contexte.** « Market est une marketplace avec livraison : sept microservices, PostgreSQL et MongoDB, Kafka et Spark pour le temps réel, un lakehouse Delta. Un générateur simule des clients pendant toute la démonstration. »

**0:20 — Commande.** Sur phileas, chercher **Casque sans fil**, **Ajouter au panier**, **Voir le panier**, **Valider la commande**. Montrer **Confirmée** et le hub de l’expédition (`HUB-LOC-…`), à retenir. À dire : la commande traverse une saga (stock réservé, paiement, confirmation) ; un refus de paiement annule et libère le stock.

**1:20 — Saturation.** Dans le terminal, saturer le hub retenu :

```powershell
docker compose run --rm simulator --scenario hub-burst --hub HUB-LOC-1 --capacity 300 --occupancy 0.95
```

Dans **Vue d’ensemble**, montrer l’alerte de saturation (mesuré le 15 décembre : 18 s entre le lancement de la commande et le statut `SATURATED`, [détail](../performance/mesures.md#streaming--de-la-rafale-à-lalerte)), puis **Logistique** : le hub passe **Saturé** (seuil de 90 %, **hypothèse** configurable). À dire : Kafka transporte les événements, Spark Structured Streaming calcule l’occupation par fenêtre avec un watermark, et les nouvelles commandes partent vers un autre hub.

**2:40 — Panne d’une instance.** Chaque service applicatif tourne en deux instances derrière la gateway. Arrêter une instance du catalogue, puis naviguer sur phileas : le catalogue répond toujours.

```powershell
docker stop market-catalog-1
```

Relancer aussitôt après la démonstration (`docker start market-catalog-1`). À dire : la gateway répartit et contourne l’instance arrêtée ; les bases restent en instance unique sur ce poste, la cible de production est décrite dans l’ADR 0018. Kafka tourne en trois brokers : pour le montrer, `docker stop market-kafka-1` (le broker qui dirige la partition), puis la rafale ou le trafic de démonstration continuent de passer ; `docker start market-kafka-1` ensuite. Les trois brokers partagent la même machine, ce qu’il faut dire. Preuves : `docs/preuves/kafka-3-brokers.md`.

**3:40 — Supervision.** Ouvrir l’onglet **Observabilité** :

- **Débit** : les requêtes de la passerelle et les messages Kafka du générateur et de la rafale ;
- **Latence** : le p95 des commandes et des lectures sous l’objectif de 1 s ;
- **Santé du transfert** : les compensations de la saga, dues aux refus de paiement du générateur ;
- **Trafic par service** : requêtes, p95 et erreurs de chaque service.

À dire : les mêmes mesures sont dans Grafana, avec des alertes ; les objectifs sont des hypothèses de démonstration, lues dans la configuration.

**4:40 — Conclusion.** « Données relationnelles et documentaires, streaming, lakehouse et supervision : tout est lancé par une seule commande et vérifié par la CI à chaque commit. »

## Plan B

- Si l’alerte de saturation tarde, montrer le hub **Saturé** dans **Logistique**, puis la courbe **Temps réel** de l’onglet **Observabilité**.
- Si une commande échoue, montrer une commande récente du générateur dans l’onglet **Commandes** de l’espace interne.

## Après la démonstration

Arrêter le générateur (Ctrl+C), relancer l’instance arrêtée, puis `make seed` pour vider l’occupation du hub saturé.

## Générateur de trafic

`make demo-traffic` passe par la gateway locale comme un client, jusqu’à Ctrl+C. Il affiche un bilan toutes les 10 secondes. Par défaut :

| Variable | Défaut | Effet |
|---|---|---|
| `READS` | `4` | Lectures du catalogue par seconde |
| `ORDERS` | `6` | Commandes par minute ; `0` les coupe |
| `FAILURES` | `0.2` | Part des commandes au paiement refusé (annulées, avec compensation) |
| `EVENTS_EVERY` | `30` | Secondes entre deux lots de 40 événements Kafka (simulateur) ; `0` les coupe |
| `BURST_AFTER` | `0` | Une rafale de saturation sur `HUB-LOC-1` après ce délai en secondes ; `0` : aucune |

Les commandes confirmées décalent la fenêtre des **Meilleures ventes** : lancer `make demo-traffic ORDERS=0` avant de montrer cet écran, ou `FAILURES=1` pour que toutes les commandes soient annulées. La commande refuse de partir hors de `ENVIRONMENT=local` ou vers une autre gateway que la boucle locale.
