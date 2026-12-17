"""Faux services pour la preuve du journal des refus (jamais utilisés hors de ce test).

Mode « auth » : imite /v1/auth/verify (204 + X-User-* pour deux jetons connus, sinon 401),
/v1/auth/users et /v1/auth/roles (403 si le rôle transmis par la passerelle n'est pas admin)
et /v1/auth/login (401 toujours).
Mode « upstream » : répond 200 à tout, pour les autres amonts (catalogue, commandes, etc.).
Rien n'est journalisé ici : seul le journal de la passerelle est examiné.
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODE = sys.argv[1]
TOKENS = {
    "valide-client": ("00000000-0000-4000-8000-0000000000c1", "client"),
    "valide-admin": ("00000000-0000-4000-8000-0000000000a1", "admin"),
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        return

    def _send(self, status, body=b"", headers=None):
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", "0" if status == 204 else str(len(body)))
        self.end_headers()
        if status != 204:
            self.wfile.write(body)

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        path = self.path.split("?", 1)[0]
        if MODE == "upstream":
            return self._send(200, b'{"ok":true}', {"Content-Type": "application/json"})
        if path == "/v1/auth/verify":
            scheme, _, token = (self.headers.get("Authorization") or "").partition(" ")
            if scheme == "Bearer" and token in TOKENS:
                user_id, role = TOKENS[token]
                return self._send(204, headers={"X-User-Id": user_id, "X-User-Role": role})
            return self._send(401, b'{"detail":"Jeton invalide"}', {"WWW-Authenticate": "Bearer"})
        if path == "/v1/auth/login":
            return self._send(401, b'{"detail":"Identifiants invalides"}')
        if path in ("/v1/auth/users", "/v1/auth/roles"):
            if self.headers.get("X-User-Role") != "admin":
                return self._send(403, json.dumps({"detail": "Accès réservé aux administrateurs"}).encode())
            return self._send(200, b'{"ok":true}', {"Content-Type": "application/json"})
        return self._send(404)

    do_GET = do_POST = do_PUT = do_DELETE = _handle


ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()  # noqa: S104 -- faux service dans un réseau Docker jetable
