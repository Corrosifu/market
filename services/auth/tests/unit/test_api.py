import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from market_auth.application.login import LoginService
from market_auth.domain.identity import Principal, Role
from market_auth.domain.throttle import FailureLimiter
from market_auth.main import create_app


@pytest.fixture
def client(users, passwords, tokens):
    app = create_app()
    app.state.users = users
    app.state.tokens = tokens
    app.state.passwords = passwords
    app.state.login = LoginService(users, passwords, tokens, FailureLimiter(10, 300))
    # Les adaptateurs sont injectés, la durée de vie de la base est testée avec Docker.
    client = TestClient(app)
    yield client
    client.close()


@pytest.mark.anyio
async def test_login_returns_token_without_cache(client, client_user, tokens):
    response = client.post("/v1/auth/login", json={"email": " CLIENT@market.test ", "password": "unit-pass"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert tokens.verify(response.json()["access_token"]) == client_user.principal


@pytest.mark.anyio
async def test_credentials_errors_have_identical_http_response(client, client_user):
    responses = [client.post("/v1/auth/login", json={"email": email, "password": "wrong"})
                 for email in (client_user.email, "unknown@market.test")]
    assert [response.status_code for response in responses] == [401, 401]
    assert responses[0].json() == responses[1].json() == {"detail": "Identifiants invalides"}


def test_throttled_response_includes_retry_after(client):
    for _ in range(10):
        assert client.post("/v1/auth/login", json={"email": "unknown", "password": "wrong"}).status_code == 401
    response = client.post("/v1/auth/login", json={"email": " UNKNOWN ", "password": "wrong"})
    assert response.status_code == 429
    assert 1 <= int(response.headers["retry-after"]) <= 300


@pytest.mark.anyio
async def test_verify_returns_only_trusted_identity_headers(client, client_user, tokens):
    response = client.get("/v1/auth/verify", headers={
        "Authorization": "Bearer " + tokens.issue(client_user.principal),
        "X-User-Role": "ops", "X-User-Id": "attacker",
    })
    assert response.status_code == 204 and not response.content
    assert response.headers["x-user-id"] == str(client_user.principal.id)
    assert response.headers["x-user-role"] == "client"


@pytest.mark.parametrize("authorization", ["", "Bearer nonsense", "Basic nonsense"])
def test_verify_refuses_invalid_authorization(client, authorization):
    response = client.get("/v1/auth/verify", headers={"Authorization": authorization})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_public_jwks_requires_no_token(client, tokens):
    response = client.get("/.well-known/jwks.json")
    assert response.status_code == 200
    assert response.json() == tokens.jwks()


@pytest.mark.anyio
async def test_admin_lists_users_without_password_hashes(client, client_user, tokens):
    admin_token = tokens.issue(Principal(uuid4(), Role.ADMIN))
    response = client.get("/v1/auth/users", headers={"Authorization": f"Bearer {admin_token}"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "items": [{"id": str(client_user.principal.id), "email": client_user.email, "role": "client"}],
    }


@pytest.mark.parametrize("role", [role for role in Role if role is not Role.ADMIN])
def test_user_listing_refuses_authenticated_non_admin_roles(client, tokens, role):
    token = tokens.issue(Principal(uuid4(), role))
    response = client.get("/v1/auth/users", headers={"Authorization": f"Bearer {token}", "X-User-Role": "admin"})
    assert response.status_code == 403


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer invalid"}])
def test_user_listing_requires_a_valid_bearer_token(client, headers):
    response = client.get("/v1/auth/users", headers=headers | {"X-User-Role": "admin"})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_login_accepts_post_only_and_bounds_input(client):
    assert client.get("/v1/auth/login").status_code == 405
    assert client.post("/v1/auth/login", json={"email": "x" * 255, "password": "wrong"}).status_code == 422


def test_validation_errors_do_not_echo_password_or_pydantic_context(client):
    submitted = "sensitive-input-" * 100
    response = client.post("/v1/auth/login", json={"email": "client@market.test", "password": submitted})
    assert response.status_code == 422
    assert submitted not in response.text
    errors = response.json()["detail"]
    assert errors and errors[0]["loc"] == ["body", "password"]
    assert all("input" not in error and "ctx" not in error for error in errors)


def test_health_is_reused_from_market_common(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_exported_openapi_matches_the_running_routes():
    contract = Path(__file__).resolve().parents[4] / "contracts/openapi/auth.json"
    assert json.loads(contract.read_text(encoding="utf-8")) == create_app().openapi()


def _bearer(tokens, role):
    return {"Authorization": "Bearer " + tokens.issue(Principal(uuid4(), role))}


@pytest.mark.anyio
async def test_admin_creates_user_who_can_then_log_in(client, tokens):
    body = {"email": " Nouveau@Market.test ", "password": "un-mot-de-passe-long", "role": "analyst"}

    created = client.post("/v1/auth/users", json=body, headers=_bearer(tokens, Role.ADMIN))

    assert created.status_code == 201
    assert created.json()["email"] == "nouveau@market.test" and created.json()["role"] == "analyst"
    assert created.headers["cache-control"] == "no-store"
    login = client.post("/v1/auth/login", json={"email": "nouveau@market.test", "password": body["password"]})
    assert tokens.verify(login.json()["access_token"]).role == Role.ANALYST


@pytest.mark.anyio
async def test_create_user_refuses_duplicates_weak_passwords_and_service_accounts(client, tokens, client_user):
    admin = _bearer(tokens, Role.ADMIN)
    duplicate = {"email": client_user.email, "password": "un-mot-de-passe-long", "role": "client"}
    assert client.post("/v1/auth/users", json=duplicate, headers=admin).status_code == 409
    weak = {"email": "faible@market.test", "password": "court", "role": "client"}
    assert client.post("/v1/auth/users", json=weak, headers=admin).status_code == 422
    technical = {"email": "svc@market.test", "password": "un-mot-de-passe-long", "role": "service_account"}
    assert client.post("/v1/auth/users", json=technical, headers=admin).status_code == 422


@pytest.mark.anyio
async def test_admin_assigns_role_but_not_to_itself(client, tokens, client_user):
    admin = _bearer(tokens, Role.ADMIN)
    changed = client.post("/v1/auth/roles", json={"email": client_user.email, "role": "logistics"}, headers=admin)
    assert changed.status_code == 200 and changed.json()["role"] == "logistics"
    unknown = client.post("/v1/auth/roles", json={"email": "inconnu@market.test", "role": "client"}, headers=admin)
    assert unknown.status_code == 404
    own = {"Authorization": "Bearer " + tokens.issue(Principal(client_user.principal.id, Role.ADMIN))}
    refused = client.post("/v1/auth/roles", json={"email": client_user.email, "role": "client"}, headers=own)
    assert refused.status_code == 409


@pytest.mark.anyio
async def test_user_administration_requires_the_admin_role(client, tokens):
    body = {"email": "x@market.test", "password": "un-mot-de-passe-long", "role": "client"}
    assert client.post("/v1/auth/users", json=body).status_code == 401
    for role in (Role.ANALYST, Role.CLIENT, Role.CATALOG_MANAGER):
        assert client.post("/v1/auth/users", json=body, headers=_bearer(tokens, role)).status_code == 403
        assert client.post("/v1/auth/roles", json={"email": "x@market.test", "role": "client"},
                           headers=_bearer(tokens, role)).status_code == 403
