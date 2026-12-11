"""Vérifie le routage NGINX avec des amonts factices et sur la pile Market."""
import os
import re
import subprocess
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import yaml

pytestmark = pytest.mark.live
ROOT = Path(__file__).resolve().parents[4]

PEER = '''
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

release = threading.Event()

class Peer(BaseHTTPRequestHandler):
    def handle_request(self):
        path = self.path.split('?', 1)[0]
        if path == '/v1/auth/verify':
            assert self.command == 'GET' and not self.headers.get('Content-Length')
            authorization = self.headers.get('Authorization')
            status = 204 if authorization == 'Bearer accepted' else 401
            if authorization == 'Bearer unavailable':
                status = 500
            self.send_response(status)
            self.send_header('X-User-Id', 'trusted-id')
            self.send_header('X-User-Role', 'client')
            self.send_header('WWW-Authenticate', 'Bearer')
            self.end_headers()
            return
        if path == '/v1/dashboard/stream':
            assert self.headers.get('X-User-Id') == 'trusted-id'
            assert self.headers.get('X-User-Role') == 'client'
            release.clear()
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            self.wfile.write(b'data: first\\n\\n')
            self.wfile.flush()
            release.wait(10)
            self.wfile.write(b'data: second\\n\\n')
            self.wfile.flush()
            return
        if path == '/release':
            release.set()
        self.send_response(500 if path == '/v1/catalog/error' else 200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps({
            'id': self.headers.get('X-User-Id', ''), 'role': self.headers.get('X-User-Role', ''),
            'body': self.rfile.read(int(self.headers.get('Content-Length', '0'))).decode(),
            'path': self.path, 'method': self.command, 'upstream': self.headers.get('Host'),
        }).encode())

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_HEAD = handle_request

ThreadingHTTPServer(('0.0.0.0', 8000), Peer).serve_forever()
'''

REQUEST = '''
import json
import urllib.error
import urllib.request

def request(path, token=None, body=None, method=None):
    headers = {'X-User-Id': 'attacker', 'X-User-Role': 'ops'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    req = urllib.request.Request('http://gateway' + path, headers=headers, data=body, method=method)
    try:
        response = urllib.request.urlopen(req, timeout=5)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        assert response.headers['Server'] == 'nginx'
        assert response.headers['X-Content-Type-Options'] == 'nosniff'
        assert response.headers['X-Frame-Options'] == 'DENY'
        return response.status, response.read()
'''

CHECK = REQUEST + '''
for path, body in [('/v1/auth/login', b'login-body'), ('/.well-known/jwks.json', None)]:
    status, raw = request(path, body=body)
    assert status == 200
    identity = json.loads(raw)
    assert identity['id'] == identity['role'] == ''

assert request('/_auth')[0] == 404
assert request('/v1/auth/verify')[0] == 404
assert request('/v1/catalog/private')[0] == 401
for path in ('/v1/catalog/products', '/v1/stream/events'):
    status, raw = request(path, 'accepted', b'original-body')
    assert status == 200
    identity = json.loads(raw)
    assert identity['id'] == 'trusted-id' and identity['role'] == 'client'
    assert identity['body'] == 'original-body'
assert request('/v1/catalog/products', 'unavailable')[0] == 503
assert request('/v1/catalog/error', 'accepted')[0] == 500
'''

PUBLIC_CHECK = REQUEST + '''
paths = ['/v1/catalog/products?first=2&q=books', '/v1/catalog/products/id',
         '/v1/catalog/categories', '/v1/catalog/categories/books/schema', '/v1/catalog/graphql']
for path in paths:
    body = b'{"query":"{ products { id } }"}' if path.endswith('graphql') else None
    status, raw = request(path, body=body)
    assert status == 200, (path, status)
    identity = json.loads(raw)
    assert identity['id'] == identity['role'] == ''  # Les en-têtes forgés sont toujours envoyés.
    assert identity['path'] == path and identity['body'] == (body.decode() if body else '')
    status, raw = request(path, 'accepted', body)
    assert status == 200 and json.loads(raw)['id'] == 'trusted-id' and json.loads(raw)['role'] == 'client'
    assert request(path, 'rejected', body)[0] == 401
    assert request(path, 'unavailable', body)[0] == 503
for method, path in [('POST', '/v1/catalog/products'), ('PATCH', '/v1/catalog/products/id'),
                     ('DELETE', '/v1/catalog/products/id'), ('POST', '/v1/catalog/products/id/archive'),
                     ('POST', '/v1/catalog/products/id/restore'), ('HEAD', '/v1/catalog/products'),
                     ('GET', '/v1/catalog/graphql')]:
    assert request(path, method=method)[0] == 401, (method, path)
    status, raw = request(path, 'accepted', method=method)
    assert status == 200
    if method != 'HEAD':
        identity = json.loads(raw)
        assert identity['method'] == method and identity['id'] == 'trusted-id'
assert request('/v1/catalog/products/id/extra')[0] == 401
assert request('/v1/catalog/prices')[0] == 404
for prefix in ['/_catalog_public', '/_catalog_authenticated']:
    assert request(prefix + '/v1/catalog/products', 'accepted')[0] == 404
for _ in range(80):
    assert request('/v1/catalog/products')[0] == 200  # Le seau public supporte la matrice de rôles.
'''

ROUTES_CHECK = REQUEST + '''
for method, path, upstream in [('GET', '/v1/auth/users', 'auth:8000'),
                               ('GET', '/v1/inventory', 'inventory:8000'),
                               ('GET', '/v1/inventory/sku', 'inventory:8000'),
                               ('PUT', '/v1/inventory/sku', 'inventory:8000')]:
    assert request(path, method=method)[0] == 401
    status, raw = request(path, 'accepted', body=b'{}' if method == 'PUT' else None, method=method)
    assert status == 200
    identity = json.loads(raw)
    assert identity['upstream'] == upstream and identity['id'] == 'trusted-id' and identity['role'] == 'client'
    assert identity['method'] == method
assert request('/v1/inventory/sku', 'accepted', method='POST')[0] in (403, 405)
assert request('/v1/dashboard/hubs')[0] == 401
assert request('/v1/dashboard/hubs', 'accepted')[0] == 502  # L'amont absent ne bloque pas le démarrage.
'''

ORDER_CHECK = REQUEST + '''
path = '/v1/orders/best-sellers?limit=3'
for token in (None, 'accepted'):  # même avec un jeton valide, la route publique ne propage aucune identité
    status, raw = request(path, token)
    assert status == 200, (token, status)
    seen = json.loads(raw)
    assert seen['id'] == seen['role'] == '' and seen['path'] == path and seen['upstream'] == 'order:8000'
assert request(path, 'rejected')[0] == 200  # le jeton n'est jamais vérifié ici
assert request('/v1/orders/best-sellers', method='HEAD')[0] == 200
for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
    assert request(path, 'accepted', body=b'{}', method=method)[0] == 405, method
# Le reste de /v1/orders reste protégé : seule l'égalité exacte est publique.
for protected in ('/v1/orders', '/v1/orders/ORD_X', '/v1/orders/summary', '/v1/orders/best-sellers/',
                  '/v1/orders/best-sellers/extra', '/v1/orders/ORD_X/shipments'):
    assert request(protected)[0] == 401, protected
    assert request(protected, 'rejected')[0] == 401, protected
status, raw = request('/v1/orders/summary', 'accepted')
assert status == 200 and json.loads(raw)['id'] == 'trusted-id' and json.loads(raw)['upstream'] == 'order:8000'
'''

SSE_CHECK = REQUEST + '''
status, raw = request('/v1/dashboard/hubs?limit=2', 'accepted')
assert status == 200 and json.loads(raw)['upstream'] == 'dashboard_api:8000'
assert json.loads(raw)['path'] == '/v1/dashboard/hubs?limit=2'
assert request('/v1/dashboard/stream')[0] == 401
assert request('/v1/dashboard/stream', 'rejected')[0] == 401
req = urllib.request.Request('http://gateway/v1/dashboard/stream?once=1',
    headers={'Authorization': 'Bearer accepted', 'X-User-Id': 'attacker', 'X-User-Role': 'ops'})
with urllib.request.urlopen(req, timeout=3) as stream:
    assert stream.headers['Content-Type'] == 'text/event-stream'
    # Le deuxième événement attend un signal ; le premier doit arriver avant ce signal.
    assert stream.readline() == b'data: first\\n'
    assert stream.readline() == b'\\n'
    with urllib.request.urlopen('http://dashboard_api:8000/release', timeout=3) as release:
        release.read()
    assert stream.readline() == b'data: second\\n'
'''

MINIO_HEADERS = (
    "X-Amz-Request-Id", "X-Amz-Id-2", "X-Amz-Meta-Sha256", "X-Minio-Deployment-Id",
    "X-Minio-Origin-Endpoint", "X-Xss-Protection",
    "Strict-Transport-Security", "X-Ratelimit-Limit", "X-Ratelimit-Remaining",
    "Access-Control-Allow-Origin", "Access-Control-Allow-Credentials",
    "Access-Control-Expose-Headers", "Vary", "X-Amz-Version-Id",
)

MINIO_ERRORS = {
    "bad-request": 400, "denied": 403, "missing": 404, "precondition": 412,
    "range": 416, "internal": 500,
}

IMAGE_REQUEST_HEADERS = {
    "Authorization": "Bearer example", "Cookie": "session=example",
    "X-User-Id": "example", "X-User-Role": "example",
}

MINIO_REQUEST_HEADERS = {
    "Range": "bytes=0-9", "If-Match": '"example"', "If-None-Match": '"other"',
    "If-Modified-Since": "Wed, 21 Oct 2015 07:28:00 GMT",
    "If-Unmodified-Since": "Wed, 21 Oct 2015 07:28:00 GMT",
    "Origin": "https://example.test", "X-Amz-Content-Sha256": "UNSIGNED-PAYLOAD",
    "X-Amz-Security-Token": "example", "X-Amz-Date": "20261201T000000Z",
}

MINIO = f'''
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

received = []

class Minio(BaseHTTPRequestHandler):
    server_version = 'Minio'

    def handle_request(self):
        if self.path == '/healthz':
            status, body = 200, b'ok'
        elif self.path == '/received':
            status, body = 200, json.dumps(received).encode()
        else:
            received.append([self.command, self.path, dict(self.headers.items())])
            status = {MINIO_ERRORS!r}.get(self.path.removeprefix('/product-images/').removesuffix('.webp'), 200)
            body = b'<Error><Code>MinioError</Code></Error>' if status >= 400 else b'upstream response'
        self.send_response(status)
        for header in {MINIO_HEADERS!r}:
            self.send_header(header, 'minio')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src *")
        self.send_header('Content-Type', 'application/xml' if status >= 400 else 'text/plain')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = handle_request

ThreadingHTTPServer(('0.0.0.0', 9000), Minio).serve_forever()
'''

IMAGE_REQUEST = f'''
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

def image(path, method='GET', extra_headers=None):
    headers = {{**{IMAGE_REQUEST_HEADERS!r}, **(extra_headers or {{}})}}
    request = Request('http://gateway' + path, method=method, headers=headers)
    try:
        response = urlopen(request, timeout=5)
    except HTTPError as error:
        response = error
    with response:
        assert response.headers['Server'] == 'nginx'
        assert response.headers.get_all('X-Content-Type-Options') == ['nosniff']
        assert response.headers.get_all('Content-Security-Policy') == [
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        ]
        assert all(header not in response.headers for header in {MINIO_HEADERS!r})
        return response.status, response.headers, response.read()

def received():
    with urlopen('http://minio:9000/received', timeout=5) as response:
        calls = json.load(response)
    for _, _, headers in calls:
        forwards = {{name.lower() for name in headers}}
        assert forwards.isdisjoint(name.lower() for name in {tuple(IMAGE_REQUEST_HEADERS | MINIO_REQUEST_HEADERS)!r})
    return [(method, path) for method, path, _ in calls]
'''


@pytest.fixture
def isolated_gateway(tmp_path):
    (tmp_path / "peer.py").write_text(PEER, encoding="utf-8")
    (tmp_path / "minio.py").write_text(MINIO, encoding="utf-8")
    peer = {
        "image": "python:3.12.16-slim-bookworm", "command": ["python", "/peer.py"],
        "volumes": [f"{tmp_path / 'peer.py'}:/peer.py:ro"],
        "healthcheck": {"test": ["CMD", "python", "-c",
            "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz').close()"],
            "interval": "1s", "timeout": "2s", "retries": 15},
    }
    spec = {
        "services": {
            "peers": {**peer, "networks": {"default": {"aliases": ["auth", "catalog", "inventory", "order"]}}},
            "dashboard": {**peer, "profiles": ["future"],
                          "networks": {"default": {"aliases": ["dashboard_api"]}}},
            "minio": {
                **peer,
                "profiles": ["images"],
                "command": ["python", "/minio.py"],
                "volumes": [f"{tmp_path / 'minio.py'}:/minio.py:ro"],
                "healthcheck": {
                    **peer["healthcheck"],
                    "test": ["CMD", "python", "-c",
                             "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9000/healthz').close()"],
                },
            },
            "gateway": {
                "image": "nginx:1.30.8-alpine",
                "volumes": [f"{ROOT / 'gateway/nginx'}:/etc/nginx/conf.d:ro"],
                "depends_on": {"peers": {"condition": "service_healthy"}},
                "healthcheck": {"test": ["CMD", "wget", "-q", "-O", "/dev/null", "http://127.0.0.1/healthz"],
                                "interval": "1s", "timeout": "2s", "retries": 15},
            },
        },
    }
    compose_file = tmp_path / "compose.yaml"
    compose_file.write_text(yaml.safe_dump(spec), encoding="utf-8")
    compose_env = tmp_path / "compose-vars"
    compose_env.touch()

    def compose(*args, code=None):
        result = subprocess.run(  # noqa: S603 -- Arguments définis par ce test, sans shell.
            ["docker", "compose", "--env-file", str(compose_env), "-p", "auth-gateway-" + project,  # noqa: S607
             "-f", str(compose_file), *args],
            input=code, capture_output=True, text=True, check=False, encoding="utf-8", timeout=90,
        )
        assert result.returncode == 0, result.stderr

    project = uuid4().hex[:12]
    try:
        compose("up", "-d", "--wait")
        yield compose
    finally:
        compose("--profile", "*", "down")


def test_nginx_overwrites_identity_strips_auth_body_and_preserves_business_500(isolated_gateway):
    isolated_gateway("exec", "-T", "peers", "python", "-", code=CHECK)


def test_public_catalog_authentication_is_optional_but_never_trusts_forged_identity(isolated_gateway):
    isolated_gateway("exec", "-T", "peers", "python", "-", code=PUBLIC_CHECK)


def test_protected_routes_resolve_their_upstream_and_stream_before_completion(isolated_gateway):
    isolated_gateway("exec", "-T", "peers", "python", "-", code=ROUTES_CHECK)
    isolated_gateway("up", "-d", "--wait", "dashboard")
    isolated_gateway("exec", "-T", "peers", "python", "-", code=SSE_CHECK)


def test_best_sellers_is_the_only_public_order_route_and_never_forwards_an_identity(isolated_gateway):
    isolated_gateway("exec", "-T", "peers", "python", "-", code=ORDER_CHECK)


@pytest.fixture
def gateway_with_minio(isolated_gateway):
    isolated_gateway("up", "-d", "--wait", "minio")
    return isolated_gateway


def test_images_proxy_only_the_object_and_filter_headers(gateway_with_minio):
    gateway_with_minio("exec", "-T", "peers", "python", "-", code=IMAGE_REQUEST + '''
key = 'A' + '_-a' * 21
status, headers, body = image('/images/' + key + '.webp?ignored=1')
assert status == 200 and body == b'upstream response'
assert headers.get_all('Content-Type') == ['image/webp']
assert headers['Cache-Control'] == 'public, max-age=86400'
status, headers, body = image('/images/' + key + '.webp', 'HEAD')
assert status == 200 and not body
status, headers, _ = image('/images/credits.json')
assert status == 200 and headers.get_all('Content-Type') == ['application/json']
assert headers['Cache-Control'] == 'no-cache'
assert received() == [
    ('GET', '/product-images/' + key + '.webp'),
    ('HEAD', '/product-images/' + key + '.webp'),
    ('GET', '/product-images/credits.json'),
]
''')


def test_images_reject_invalid_paths_and_methods_before_proxying(gateway_with_minio):
    gateway_with_minio("exec", "-T", "peers", "python", "-", code=IMAGE_REQUEST + '''
invalid_suffixes = ('%2e%2e/photo.webp', 'a/%2e%2e/photo.webp', 'a%2Fb.webp', '%2Fphoto.webp',
                    'a%3Fb.webp', 'a/b.webp', 'a/../photo.webp', 'a' * 65 + '.webp', 'other.json', '',
                    'x.WEBP', 'CREDITS.json', 'x.webp%0a', 'credits.json/', '%252e', '%252e.webp')
for path in ['//images/x.webp', '/./images/x.webp', *('/images/' + suffix for suffix in invalid_suffixes)]:
    assert image(path)[0] == 404, path
for method in ('PUT', 'POST', 'PATCH', 'DELETE', 'OPTIONS'):
    for path in ('/images/photo.webp', '/images/credits.json'):
        assert image(path, method)[0] in (403, 404, 405), (method, path)
assert received() == []
''')


def test_images_hide_upstream_errors_and_work_without_minio(isolated_gateway):
    isolated_gateway("exec", "-T", "peers", "python", "-", code=IMAGE_REQUEST + '''
assert image('/healthz')[0] == 200
for path in ('/images/photo.webp', '/images/credits.json'):
    status, headers, _ = image(path)
    assert status == 404 and 'Cache-Control' not in headers
''')
    isolated_gateway("up", "-d", "--wait", "minio")
    isolated_gateway("exec", "-T", "peers", "python", "-", code=IMAGE_REQUEST + f'''
keys = {tuple(MINIO_ERRORS)!r}
for key in keys:
    status, headers, body = image('/images/' + key + '.webp', extra_headers={MINIO_REQUEST_HEADERS!r})
    assert status == 404, (key, status)
    assert 'Cache-Control' not in headers and headers.get_content_type() == 'text/html'
    assert b'<Error>' not in body and b'MinioError' not in body
assert received() == [('GET', '/product-images/' + key + '.webp') for key in keys]
''')


@pytest.fixture(scope="module")
def live_gateway():
    url = os.environ.get("MARKET_GATEWAY_URL", "http://127.0.0.1:8080")
    with httpx.Client(base_url=url, timeout=5) as gateway:
        try:
            ready = gateway.get("/healthz").status_code == 200
        except httpx.RequestError:
            ready = False
        if not ready:
            message = f"Pile Market indisponible sur {url}/healthz. Démarrer la pile avec `make up`."
            if os.environ.get("MARKET_REQUIRE_LIVE") == "1":
                pytest.fail(message)
            pytest.skip(message)
        yield gateway


def test_unknown_frontend_path_serves_the_app_but_unknown_api_path_does_not(live_gateway):
    page = live_gateway.get("/chemin-inconnu")
    assert page.status_code == 200
    assert page.headers["Content-Type"].startswith("text/html")
    assert 'id="root"' in page.text
    assert 'id="root"' not in live_gateway.get("/v1/inconnu").text


def test_missing_asset_returns_404(live_gateway):
    assert live_gateway.get("/assets/absent.js").status_code == 404


def test_security_headers_on_app_and_api_responses(live_gateway):
    for path in ("/", "/v1/inconnu"):
        headers = live_gateway.get(path).headers
        assert headers["Content-Security-Policy"], path
        assert "unsafe-inline" not in headers["Content-Security-Policy"], path
        assert headers["Referrer-Policy"], path


def test_index_disables_cache_and_a_built_asset_is_immutable(live_gateway):
    index = live_gateway.get("/index.html")
    assert index.status_code == 200
    assert index.headers["Cache-Control"] == "no-store"
    asset_path = re.search(r'(?:src|href)="(/assets/[^"]+)"', index.text)
    assert asset_path is not None, "index.html doit référencer un fichier compilé"
    asset = live_gateway.get(asset_path[1])
    assert asset.status_code == 200
    assert {"public", "max-age=31536000", "immutable"} <= {
        directive.strip() for directive in asset.headers["Cache-Control"].split(",")
    }


def test_internal_service_routes_return_404(live_gateway):
    for path in ("/v1/catalog/prices", "/v1/reservations", "/v1/payments", "/v1/hubs"):
        assert live_gateway.get(path).status_code == 404, path
