# Soutenance Market (site phileas)

Versions courtes : [démonstration en 5 minutes](soutenance-5min.md) et [démonstration par compétence du titre RNCP](rncp.md). Prévoir 20 minutes à l'oral pour ce scénario complet, dont 4 minutes de marge (20 % du créneau de chaque scène). Effectuer le [lancement à froid](#checklist-de-lancement-à-froid) avant le créneau. Exécuter les commandes des scènes depuis la racine du dépôt, dans PowerShell et sur le projet Compose préparé pour la soutenance. Garder les sessions client et interne dans deux profils de navigateur distincts.

| Créneau | Démonstration | Marge incluse |
|---|---|---:|
| 0–5 min | Commande, refus de paiement et compensation | 1 min |
| 5–10 min | Saturation et réaffectation d'un colis | 1 min |
| 10–20 min | Panne de paiement, arrêt de Spark et reprise | 2 min |

Consigner le temps du lancement à froid et les durées mesurées des scènes dans le [journal des répétitions](rehearsals.md).

## Scène 1 — De la commande à la compensation (5 minutes)

**Chrono** — 0:00–1:30, commande et suivi. 1:30–4:00, paiement refusé, stock et trace. 4:00–5:00, marge.

**Plan B à annoncer avant le premier clic.** « Si la commande ou la trace tarde, je montrerai l’enregistrement de la répétition avec la commande, le stock et le même identifiant dans Jaeger et les journaux. »

1. Sur [phileas](http://127.0.0.1:8080), chercher le **Casque sans fil** des fixtures (`SKU-F17E00000001`) et ouvrir sa fiche. Cliquer sur **Ajouter au panier**, puis sur **Voir le panier**. Cliquer sur **Valider la commande**, se connecter avec `customer@market.test` via **Se connecter**, puis cliquer de nouveau sur **Valider la commande**.
2. Dans **Suivi de commande**, montrer le statut **Confirmée** et la section **Expéditions**. Cliquer sur **Actualiser** si nécessaire. Relever le hub indiqué sous l’expédition pour la scène suivante. Cliquer sur **Retour à mes commandes** et repérer le lien **Commande …** par sa référence.
3. Dans le terminal préparé, relever `available` et `reserved` de `SKU-DEMO-1` avec le compte interne, puis forcer un refus de paiement sur une nouvelle commande. La clé empêche un double envoi de la même commande. L’en-tête `traceparent` fixe l’identifiant de la trace à retrouver.

   ```powershell
   $sku = 'SKU-DEMO-1'
   $stockUrl = "$base/v1/inventory/$sku"
   $stockBefore = Invoke-RestMethod $stockUrl -Headers $internal
   $stockBefore | Select-Object sku, available, reserved

   $traceId = [guid]::NewGuid().ToString('N')
   $spanId = [guid]::NewGuid().ToString('N').Substring(0, 16)
   $orderHeaders = $customer.Clone()
   $orderHeaders['Idempotency-Key'] = [guid]::NewGuid().ToString()
   $orderHeaders['traceparent'] = "00-${traceId}-${spanId}-01"
   $orderHeaders['X-Simulate-Failure'] = 'payment'
   $failed = Invoke-RestMethod "$base/v1/orders" -Method Post -Headers $orderHeaders -ContentType 'application/json' -Body '{"lines":[{"sku":"SKU-DEMO-1","quantity":1}]}'
   Invoke-RestMethod "$base/v1/orders/$($failed.id)" -Headers $customer | Select-Object id, status
   Invoke-RestMethod $stockUrl -Headers $internal | Select-Object sku, available, reserved
   "http://127.0.0.1:16686/trace/$traceId"
   ```

4. Montrer `CANCELLED` et les mêmes quantités disponible et réservée qu’avant la tentative. Dans **Mes commandes**, cliquer sur **Actualiser**, puis sur **Commande …** pour la référence affichée dans le terminal. Montrer **Annulée**.
5. Dans l’onglet [Jaeger](http://127.0.0.1:16686), coller l’URL affichée dans le terminal. Actualiser après quelques secondes si la trace est encore en cours d’export. Déplier les opérations de `order`, `payment` et `inventory`. Montrer le refus de paiement et l’appel qui libère le stock. Afficher ensuite les journaux filtrés sur le même `trace_id`.

   ```powershell
   docker compose logs --since 5m --no-color order payment inventory |
     Where-Object { $_ -match ('"trace_id"\s*:\s*"' + $traceId + '"') }
   ```

## Scène 2 — Saturation et réaffectation d’un colis (5 minutes)

**Chrono** — 0:00–2:30, rafale et alerte. 2:30–4:00, nouvelle commande et comparaison des hubs. 4:00–5:00, marge.

**Plan B à annoncer avant de lancer le simulateur.** « Si l’alerte tarde, je montrerai la capture de l’alerte et de la saturation, puis l’enregistrement de l’affectation du colis suivant. »

1. Ouvrir [l’espace interne](http://127.0.0.1:8080/#/interne) avec `admin@market.test`. Cliquer sur **Vue d’ensemble** et garder la page ouverte pour recevoir l’alerte.
2. Reprendre la commande `hub-burst` du [déroulé phileas](s6.md#déclencher-une-saturation-et-montrer-lâge-des-données). À l’invite, saisir le hub local de 300 places relevé sur la commande confirmée (`HUB-LOC-1` à `HUB-LOC-4`). Lancer la rafale une seule fois.

   ```powershell
   $hub = Read-Host 'Hub affiché sur la première expédition'
   docker compose run --rm simulator --scenario hub-burst --hub $hub --capacity 300 --occupancy 0.95
   ```

3. Dans **Vue d’ensemble**, repérer l’alerte de saturation pour ce hub dans **Alertes**. Cliquer sur **Logistique** et montrer la ligne correspondante dans **Hubs**, colonne **Occupation temps réel**, avec le badge **Saturé**. Le seuil de 90 % est une **hypothèse** configurable. Répéter la lecture ci-dessous jusqu’à voir `SATURATED` avant la commande suivante.

   ```powershell
   Invoke-RestMethod "$base/v1/hubs/$hub" -Headers $internal | Select-Object hub_id, status, occupied, capacity
   ```

4. Dans l’onglet client, revenir au [catalogue](http://127.0.0.1:8080/#/), ouvrir le même produit s’il reste disponible, puis cliquer sur **Ajouter au panier** → **Voir le panier** → **Valider la commande**. Dans **Suivi de commande**, cliquer sur **Actualiser** au besoin et montrer le nouveau hub dans **Expéditions**. Comparer les deux références. L’alerte écarte le hub saturé des nouvelles affectations et les colis déjà affectés y restent.
5. **Promesse de livraison (1 minute).** Toujours dans **Suivi de commande**, sous chaque expédition, lire la promesse : « La moitié des colis comparables arrive avant le … (p50), neuf sur dix avant le … (p90) », avec la mention « colis synthétiques » et la base de 1 262 colis. Ces valeurs sont des **hypothèses** mesurées sur des données synthétiques. Pour un colis affecté au hub saturé avant l’alerte, cliquer sur **Actualiser** : la ligne devient « hub en tension : date non garantie » et la version 1 reste visible, barrée. La plateforme ne réécrit pas sa promesse, elle ajoute une version. À dire : la fenêtre est unique pour tous les hubs, c’est un choix de périmètre ; aucun taux de promesses tenues n’est calculé. Plan B : montrer le même historique par l’API (`GET /v1/shipments/{id}`, champ `promises`).

## Scène 3 — Panne de paiement et reprise de Spark (10 minutes)

**Chrono** — 0:00–3:00, arrêt et retour de `payment`. 3:00–8:00, arrêt de Spark, retard et rattrapage. 8:00–10:00, marge.

**Plan B à annoncer avant les arrêts.** « Si les écrans tardent, je montrerai l’enregistrement de l’état dégradé et de l’alerte, puis celui du retard Kafka et de son retour au niveau de départ. »

### Arrêter puis relancer le paiement

1. Ouvrir [Grafana](http://127.0.0.1:3000), cliquer sur **Dashboards**, puis sur [Services](http://127.0.0.1:3000/d/market-services/services). Dans **Disponibilité des services**, repérer la série `payment` à **OK**. Arrêter le service.

   ```powershell
   docker compose stop payment
   ```

2. Attendre la collecte suivante et montrer **Dégradé** pour `payment`. Ouvrir [Alert rules](http://127.0.0.1:3000/alerting/list) dans un autre onglet, déplier le dossier **Market**, ouvrir **Service injoignable** et repérer l’instance `job=payment` en **Firing**. La cible doit rester injoignable pendant 30 s après la première évaluation positive (**hypothèse**). Compter aussi le délai de collecte et de rafraîchissement.
3. Relancer le service, revenir au tableau **Services** et montrer le retour à **OK**. Dans **Service injoignable**, vérifier que l’instance `payment` est revenue à l’état normal.

   ```powershell
   docker compose start payment
   ```

### Arrêter puis relancer Spark Streaming

1. Dans Grafana, cliquer sur **Dashboards**, puis sur [Kafka et streaming](http://127.0.0.1:3000/d/market-kafka-streaming/kafka-et-streaming). Prendre **Last 5 minutes** dans le sélecteur de période. Repérer **Disponibilité de Spark Streaming** et attendre que **Retard du traitement Spark** affiche une série proche de zéro. Avant l’arrêt, relever le nombre d’événements distincts ingérés. Garder les autres sources de trafic arrêtées pendant cette mesure.

   ```powershell
   $countSql = 'SELECT count(*) FROM realtime.ingested_events'
   $before = [long](docker compose exec -T postgres psql -U postgres -d market -v ON_ERROR_STOP=1 -tA -c $countSql)
   docker compose stop spark-streaming
   docker compose run --rm simulator --scenario count --events 50 --duplicate-rate 0.2
   ```

2. Cliquer sur **Refresh** et montrer la hausse dans **Retard du traitement Spark**, par partition de `shipments.events`. Même quand Spark est arrêté, Grafana soustrait à l’offset courant de Kafka le dernier offset traité que Prometheus a conservé sur la dernière heure, partition par partition.
3. Relancer Spark sans supprimer son volume de checkpoint. Dans le même tableau, suivre **Débit de traitement Spark**, puis le retour du **Retard du traitement Spark** au niveau de départ. Une fois le lot absorbé, afficher le résultat du comptage, attendu à 50.

   ```powershell
   docker compose start spark-streaming
   # Après le rattrapage visible dans Grafana
   $after = [long](docker compose exec -T postgres psql -U postgres -d market -v ON_ERROR_STOP=1 -tA -c $countSql)
   $after - $before
   ```

4. Citer le test de reprise de Spark après arrêt, qui arrête Spark, publie 50 événements distincts avec des copies et vérifie que les 50 sont ingérés après redémarrage. Le checkpoint reprend la lecture à la dernière position enregistrée et l’écriture idempotente en PostgreSQL dédoublonne les événements par `event_id`.

Si un repli est nécessaire, relancer d’abord le service arrêté avec la commande `start` correspondante.

## Scène complémentaire — Haute disponibilité (3 minutes)

1. Fermer les programmes inutiles : la démonstration double les services et la mémoire du poste est limitée.
2. Lancer `make ha-check` avec la pile `core` démarrée. La commande affiche, pour chaque service, les deux instances saines, la répartition des requêtes entre elles et les réponses après l'arrêt d'une instance.
3. Montrer qu'il n'y a aucune erreur après l'arrêt : 40 réponses 200 sur 40 pour `catalog`, `order` et `auth`. Pour `inventory` et `delivery`, annoncer que les 404 attendus prouvent que le service répond.
4. Phrase de défense : « Market tolère la panne d'une instance de ses services applicatifs. Les bases, le broker Kafka et le stockage objet restent en instance unique sur un seul poste : la cible de production (trois brokers, réplique PostgreSQL avec bascule, ensemble de réplication MongoDB, plusieurs instances sur Kubernetes) est décrite dans l'ADR 0018 mais n'est pas réalisée. »
5. Ne pas annoncer : une commande complète pendant la panne d'une instance (non testée), ni de haute disponibilité de l'infrastructure.

## Checklist de lancement à froid

- [ ] Depuis un clone propre, préparer la configuration locale à partir de `.env.example` et les clés RS256. [Instructions de lancement](../../README.md#lancement-à-froid)
- [ ] Depuis la racine du dépôt, chronométrer `make up-demo` jusqu'à la fin du seed. Si le téléchargement est indisponible, noter le repli sur le petit catalogue. Pour la répétition sur clone propre, la durée relevée est celle du premier lancement.
- [ ] Ouvrir [phileas](http://127.0.0.1:8080) et [l’espace interne](http://127.0.0.1:8080/#/interne). Vérifier que le **Casque sans fil** est disponible pour deux achats. Dans **Logistique**, vérifier qu’au moins deux hubs locaux parmi `HUB-LOC-1` à `HUB-LOC-4` peuvent recevoir de nouveaux colis. Les hubs importés `HUB_SYN_…` servent à la consultation de l'historique.
- [ ] Ouvrir [Grafana](http://127.0.0.1:3000), [Alert rules](http://127.0.0.1:3000/alerting/list) et [Jaeger](http://127.0.0.1:16686). Vérifier que les services sont **OK** et les disjoncteurs fermés. Dans **Kafka et streaming**, vérifier que **Retard du traitement Spark** affiche une série. Si elle manque, lancer `docker compose run --rm simulator --scenario count --events 20`, puis attendre que Prometheus collecte le premier lot non vide.
- [ ] Juste avant la première scène et avant de partager l’écran, préparer les deux autorisations d’API dans le terminal. Saisir les mots de passe locaux dans les champs masqués.

  ```powershell
  $base = 'http://127.0.0.1:8080'
  function Get-DemoHeaders($email) {
    $credential = Get-Credential -UserName $email -Message 'Compte local de démonstration'
    $body = @{ email = $email
               password = $credential.GetNetworkCredential().Password } | ConvertTo-Json
    $login = Invoke-RestMethod "$base/v1/auth/login" -Method Post -ContentType 'application/json' -Body $body
    @{ Authorization = "Bearer $($login.access_token)" }
  }
  $customer = Get-DemoHeaders 'customer@market.test'
  $internal = Get-DemoHeaders 'admin@market.test'
  ```

- [ ] Ouvrir l’onglet de repli sur les captures et les enregistrements de la répétition. Vérifier qu’ils montrent les références, les états et les mesures attendus.

Ne jamais montrer le fichier `.env`, les mots de passe, les jetons ni les en-têtes d’autorisation, y compris dans les captures et les enregistrements.
