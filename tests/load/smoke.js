import { check, fail } from 'k6';
import exec from 'k6/execution';
import http from 'k6/http';

const baseUrl = (__ENV.K6_BASE_URL || 'http://gateway').replace(/\/+$/, '');
const jsonHeaders = { 'Content-Type': 'application/json' };

export const options = {
  scenarios: {
    smoke: {
      executor: 'shared-iterations',
      vus: 1,
      iterations: 3,
      maxDuration: '30s',
    },
  },
  maxRedirects: 0,
  thresholds: {
    checks: ['rate==1'],
    http_req_failed: ['rate<0.01'],
    'http_req_duration{name:catalogue}': ['p(95)<750'],
    'http_req_duration{name:connexion}': ['p(95)<2000'],
    'http_req_duration{name:commande}': ['p(95)<2000'],
    iterations: ['count==3'],
  },
};

export function setup() {
  if (!__ENV.K6_EMAIL || !__ENV.K6_PASSWORD) {
    exec.test.abort('Renseignez K6_EMAIL et K6_PASSWORD pour un compte acheteur de test.');
  }
  return { runId: crypto.randomUUID() };
}

function requireResponse(response, status, label, isValid) {
  let payload;
  if (response.status === status) {
    try {
      payload = response.json();
    } catch {
      // Une réponse non JSON fait échouer le contrôle ci-dessous.
    }
  }
  if (!check(payload, { [label]: (data) => data != null && isValid(data) })) {
    fail(`${label} : réponse inattendue (HTTP ${response.status}).`);
  }
  return payload;
}

export default function ({ runId }) {
  const iteration = exec.scenario.iterationInTest;
  const catalogue = http.get(`${baseUrl}/v1/catalog/products?first=50`, {
    tags: { name: 'catalogue' },
  });
  const { items } = requireResponse(
    catalogue, 200, 'catalogue lisible', (data) => Array.isArray(data.items),
  );
  const available = items.filter((product) => product?.in_stock === true && product.sku);
  const product = available.length ? available[iteration % available.length] : undefined;
  const sku = __ENV.K6_SKU || product?.sku;
  if (!check(sku, { 'SKU à commander renseigné': Boolean })) {
    fail('Aucun produit en stock dans le catalogue. Chargez le jeu de test ou renseignez K6_SKU.');
  }

  const login = http.post(`${baseUrl}/v1/auth/login`, JSON.stringify({
    email: __ENV.K6_EMAIL,
    password: __ENV.K6_PASSWORD,
  }), {
    headers: jsonHeaders,
    tags: { name: 'connexion' },
  });
  const { access_token: token } = requireResponse(
    login, 200, 'connexion réussie',
    (data) => typeof data.access_token === 'string' && data.access_token.length > 0,
  );

  const order = http.post(`${baseUrl}/v1/orders`, JSON.stringify({
    lines: [{ sku, quantity: 1 }],
  }), {
    headers: {
      ...jsonHeaders,
      Authorization: `Bearer ${token}`,
      'Idempotency-Key': `k6-${runId}-${iteration}`,
    },
    tags: { name: 'commande' },
  });
  requireResponse(
    order, 201, 'commande confirmée',
    (data) => typeof data.id === 'string' && data.id.length > 0 && data.status === 'CONFIRMED',
  );
}
