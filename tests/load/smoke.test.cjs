const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const { createServer } = require('node:http');
const { test } = require('node:test');

async function runSmoke({ loginStatus = 200, orderStatus = 'CONFIRMED' } = {}) {
  const requests = [];
  const server = createServer(async (request, response) => {
    let body = '';
    for await (const chunk of request) body += chunk;
    const path = new URL(request.url, 'http://localhost').pathname;
    requests.push({ method: request.method, path, headers: request.headers, body });

    response.setHeader('Content-Type', 'application/json');
    if (path === '/v1/catalog/products') {
      response.end(JSON.stringify({ items: [
        { sku: 'SKU-EPUISE', in_stock: false },
        { sku: 'SKU-SMOKE', in_stock: true },
      ] }));
    } else if (path === '/v1/auth/login') {
      response.statusCode = loginStatus;
      response.end(JSON.stringify(loginStatus === 200 ? { access_token: 'jeton-fictif' } : {}));
    } else if (path === '/v1/orders') {
      response.statusCode = 201;
      response.end(JSON.stringify({ id: 'commande-fictive', status: orderStatus }));
    } else {
      response.statusCode = 404;
      response.end('{}');
    }
  });
  server.listen(0, '0.0.0.0');
  await once(server, 'listening');

  try {
    const k6 = spawn('docker', [
      'run', '--rm', '--add-host', 'host.docker.internal:host-gateway',
      '--mount', `type=bind,source=${__dirname},target=/tests/load,readonly`,
      '-e', `K6_BASE_URL=http://host.docker.internal:${server.address().port}`,
      '-e', 'K6_EMAIL=smoke@example.test', '-e', 'K6_PASSWORD=mot-de-passe-fictif',
      'grafana/k6:1.6.1', 'run', '--quiet', '/tests/load/smoke.js',
    ]);
    let output = '';
    k6.stdout.on('data', (chunk) => { output += chunk; });
    k6.stderr.on('data', (chunk) => { output += chunk; });
    const [code] = await once(k6, 'close');
    return { code, output, requests };
  } finally {
    server.close();
  }
}

test('enchaîne catalogue, connexion et commande confirmée avec une clé par achat', async () => {
  const { code, output, requests } = await runSmoke();
  assert.equal(code, 0, output);
  const parcours = ['GET /v1/catalog/products', 'POST /v1/auth/login', 'POST /v1/orders'];
  assert.deepEqual(requests.map(({ method, path }) => `${method} ${path}`), [
    ...parcours, ...parcours, ...parcours,
  ]);
  const logins = requests.filter(({ path }) => path === '/v1/auth/login');
  for (const { body } of logins) {
    assert.deepEqual(JSON.parse(body), {
      email: 'smoke@example.test', password: 'mot-de-passe-fictif',
    });
  }
  const orders = requests.filter(({ path }) => path === '/v1/orders');
  const keys = new Set();
  for (const { headers, body } of orders) {
    assert.equal(headers.authorization, 'Bearer jeton-fictif');
    assert.ok(headers['idempotency-key']);
    keys.add(headers['idempotency-key']);
    assert.deepEqual(JSON.parse(body), { lines: [{ sku: 'SKU-SMOKE', quantity: 1 }] });
  }
  assert.equal(keys.size, orders.length);
});

test('échoue après un refus de connexion et ne soumet aucune commande', async () => {
  const { code, output, requests } = await runSmoke({ loginStatus: 401 });
  assert.equal(code, 99, output);
  assert.match(output, /connexion réussie/);
  assert.ok(requests.some(({ path }) => path === '/v1/auth/login'));
  assert.ok(requests.every(({ path }) => path !== '/v1/orders'));
});

test('échoue si une réponse 201 annonce une commande annulée', async () => {
  const { code, output, requests } = await runSmoke({ orderStatus: 'CANCELLED' });
  assert.equal(code, 99, output);
  assert.match(output, /commande confirmée/);
  assert.ok(requests.some(({ path }) => path === '/v1/orders'));
});
