"""Matrice de sécurité au niveau HTTP du service auth : chaque jeton refusé donne 401, un jeton valide donne 204.

Les tests de `test_tokens.py` vérifient le vérificateur ; ceux-ci passent par la route `/v1/auth/verify`, celle que la
passerelle appelle (`auth_request`) avant chaque route protégée. Un 401 ici devient un 401 pour le client.
"""

import time
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from market_auth.application.login import LoginService
from market_auth.domain.identity import Role
from market_auth.domain.throttle import FailureLimiter
from market_auth.main import create_app


@pytest.fixture
def client(users, passwords, tokens):
    app = create_app()
    app.state.users = users
    app.state.tokens = tokens
    app.state.passwords = passwords
    app.state.login = LoginService(users, passwords, tokens, FailureLimiter(3, 300))
    # Les adaptateurs sont injectés : sans gestionnaire de contexte, la durée de vie (base, Settings) n'est pas lancée.
    test_client = TestClient(app)
    yield test_client
    test_client.close()


def claims(**change):
    base = {"sub": str(uuid4()), "role": "client", "exp": int(time.time()) + 900,
            "iss": "test-auth", "aud": "test-market"}
    return base | change


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def other_private_key():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    )


def test_valid_token_is_accepted_with_trusted_identity_headers(client, tokens, rsa_keys):
    token = jwt.encode(claims(role="ops"), rsa_keys[0], algorithm="RS256", headers={"kid": tokens.kid})
    response = client.get("/v1/auth/verify", headers=bearer(token))
    assert response.status_code == 204
    assert response.headers["x-user-role"] == Role.OPS.value


@pytest.mark.parametrize("case", [
    "expired", "expired_by_one_second", "wrong_signing_key", "unknown_kid", "alg_none", "wrong_audience",
    "wrong_issuer", "missing_exp", "unknown_role",
])
def test_every_refused_token_gets_401_with_a_bearer_challenge(client, tokens, rsa_keys, case):
    kid = {"kid": tokens.kid}
    forged = {
        "expired": lambda: jwt.encode(claims(exp=int(time.time()) - 3600), rsa_keys[0], "RS256", headers=kid),
        "expired_by_one_second": lambda: jwt.encode(
            claims(exp=int(time.time()) - 1), rsa_keys[0], "RS256", headers=kid),
        "wrong_signing_key": lambda: jwt.encode(claims(), other_private_key(), "RS256", headers=kid),
        "unknown_kid": lambda: jwt.encode(claims(), rsa_keys[0], "RS256", headers={"kid": "inconnu"}),
        "alg_none": lambda: jwt.encode(claims(), key=None, algorithm="none", headers=kid),
        "wrong_audience": lambda: jwt.encode(claims(aud="autre"), rsa_keys[0], "RS256", headers=kid),
        "wrong_issuer": lambda: jwt.encode(claims(iss="autre"), rsa_keys[0], "RS256", headers=kid),
        "missing_exp": lambda: jwt.encode({k: v for k, v in claims().items() if k != "exp"},
                                          rsa_keys[0], "RS256", headers=kid),
        "unknown_role": lambda: jwt.encode(claims(role="superadmin"), rsa_keys[0], "RS256", headers=kid),
    }[case]()
    response = client.get("/v1/auth/verify", headers=bearer(forged))
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert "x-user-id" not in response.headers and "x-user-role" not in response.headers


def test_missing_authorization_header_gets_401(client):
    response = client.get("/v1/auth/verify")
    assert response.status_code == 401


@pytest.mark.anyio
async def test_quota_exceeded_on_login_gets_429_with_retry_after_while_a_valid_login_stays_possible_for_others(
    client, client_user,
):
    for _ in range(3):
        assert client.post("/v1/auth/login", json={"email": "cible@market.test", "password": "faux"}).status_code == 401
    blocked = client.post("/v1/auth/login", json={"email": "cible@market.test", "password": "faux"})
    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["retry-after"]) <= 300
    other = client.post("/v1/auth/login", json={"email": client_user.email, "password": "mauvais"})
    assert other.status_code == 401  # un autre compte n'est pas bloqué par le quota de la cible
