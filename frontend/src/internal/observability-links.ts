/** Liens de navigation vers les outils d'observabilité (profil Docker `obs`, publiés sur 127.0.0.1).
    Ce ne sont pas des appels d'API : l'utilisateur les ouvre dans un autre onglet. */
export const GRAFANA_URL = "http://localhost:3000";
export const JAEGER_URL = "http://localhost:16686";

export const DASHBOARD_LINKS = [
  { label: "Tous les tableaux de bord", description: "Liste des tableaux Market dans Grafana.", href: `${GRAFANA_URL}/dashboards` },
  { label: "Kafka et streaming", description: "Lag, débit et fenêtres Spark.", href: `${GRAFANA_URL}/d/market-kafka-streaming` },
  { label: "Saga et passerelle", description: "Commandes, saga et trafic de la passerelle.", href: `${GRAFANA_URL}/d/market-saga-passerelle` },
  { label: "Services", description: "Latence, erreurs et état des services.", href: `${GRAFANA_URL}/d/market-services` },
  { label: "Jaeger", description: "Traces distribuées OpenTelemetry.", href: JAEGER_URL },
] as const;
