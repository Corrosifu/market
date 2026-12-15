import { check, fail } from 'k6';
import exec from 'k6/execution';
import http from 'k6/http';

// Mesure de débit et de latence par la passerelle (C2.4). Trois scénarios qui se suivent,
// pour que l'un ne perturbe pas la mesure du suivant. Hypothèses de charge : voir
// docs/performance/mesures.md. Les commandes consomment du stock : pile d'essai seulement.
const baseUrl = (__ENV.K6_BASE_URL || 'http://gateway').replace(/\/+$/, '');
const jsonHeaders = { 'Content-Type': 'application/json' };
const graphqlQuery = '{ products(first: 20) { id title category } }';

export const options = {
  scenarios: {
    lecture_rest: {
      executor: 'ramping-arrival-rate',
      exec: 'lectureRest',
      startRate: 10,
      timeUnit: '1s',
      preAllocatedVUs: 50,
      maxVUs: 300,
      stages: [
        { target: 25, duration: '20s' },
        { target: 50, duration: '20s' },
        { target: 100, duration: '20s' },
      ],
    },
    lecture_graphql: {
      executor: 'constant-arrival-rate',
      exec: 'lectureGraphql',
      startTime: '70s',
      rate: 25,
      timeUnit: '1s',
      duration: '20s',
      preAllocatedVUs: 30,
      maxVUs: 100,
    },
    commandes: {
      executor: 'constant-arrival-rate',
      exec: 'commande',
      startTime: '100s',
      rate: 1,
      timeUnit: '1s',
      duration: '30s',
      preAllocatedVUs: 10,
      maxVUs: 30,
    },
  },
  maxRedirects: 0,
  summaryTrendStats: ['avg', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
  thresholds: {
    'http_req_duration{name:catalogue}': ['p(95)<750'],
    'http_req_duration{name:graphql}': ['p(95)<750'],
    'http_req_duration{name:commande}': ['p(95)<2000'],
    'http_req_failed{name:catalogue}': ['rate<0.01'],
    'http_req_failed{name:graphql}': ['rate<0.01'],
  },
};

export function setup() {
  if (!__ENV.K6_EMAIL || !__ENV.K6_PASSWORD) {
    exec.test.abort('Renseignez K6_EMAIL et K6_PASSWORD pour un compte acheteur de test.');
  }
  const login = http.post(`${baseUrl}/v1/auth/login`, JSON.stringify({
    email: __ENV.K6_EMAIL,
    password: __ENV.K6_PASSWORD,
  }), { headers: jsonHeaders, tags: { name: 'connexion' } });
  if (login.status !== 200) fail(`connexion refusée (HTTP ${login.status}).`);
  return { token: login.json('access_token'), runId: crypto.randomUUID() };
}

export function lectureRest() {
  const response = http.get(`${baseUrl}/v1/catalog/products?first=20`, { tags: { name: 'catalogue' } });
  check(response, { 'catalogue 200': (r) => r.status === 200 });
}

export function lectureGraphql() {
  const response = http.post(`${baseUrl}/v1/catalog/graphql`, JSON.stringify({ query: graphqlQuery }), {
    headers: jsonHeaders,
    tags: { name: 'graphql' },
  });
  check(response, { 'graphql 200': (r) => r.status === 200 && !r.body.includes('"errors"') });
}

// Une commande sur trois simule un refus de paiement (compensation de la saga).
export function commande({ token, runId }) {
  const iteration = exec.scenario.iterationInTest;
  const refus = iteration % 3 === 2;
  const response = http.post(`${baseUrl}/v1/orders`, JSON.stringify({
    lines: [{ sku: __ENV.K6_SKU || 'SKU-DEMO-1', quantity: 1 }],
  }), {
    headers: {
      ...jsonHeaders,
      Authorization: `Bearer ${token}`,
      'Idempotency-Key': `mesure-${runId}-${iteration}`,
      ...(refus ? { 'X-Simulate-Failure': 'payment' } : {}),
    },
    tags: { name: refus ? 'commande_refusee' : 'commande' },
  });
  check(response, { 'commande traitée': (r) => r.status === 201 || (refus && r.status === 402) || (refus && r.status === 409) });
}
