"""Sécurité de dashboard_api : déclaration OpenAPI, identité vide et rôles inconnus.

La matrice des rôles réels (analyste, vendeur, client, administrateur) et le 401 sans identité sont déjà vérifiés par
`test_dashboard_roles_and_anonymous_matrix` et par `test_metrics.py` : ils ne sont pas répétés ici. Les gardes
refusent avant toute lecture, l'application est donc utilisée sans son cycle de vie.
"""
import pytest
from fastapi.testclient import TestClient
from market_dashboard_api.main import app, create_app

PROTECTED = {
    ("get", f"/v1/dashboard/{name}")
    for name in ("overview", "orders", "hubs", "shipments/delays", "stock", "services", "metrics", "access", "stream")
}
PUBLIC = {("get", "/healthz"), ("get", "/readyz")}


def test_openapi_declares_bearer_on_every_protected_route_and_only_there() -> None:
    document = app.openapi()
    operations = {(method, path) for path, item in document["paths"].items() for method in item}

    assert operations == PROTECTED | PUBLIC, "route nouvelle : la classer protégée ou publique"
    assert document["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    for method, path in PROTECTED:
        assert document["paths"][path][method]["security"] == [{"HTTPBearer": []}], (method, path)
    for method, path in PUBLIC:
        assert "security" not in document["paths"][path][method], (method, path)


@pytest.mark.parametrize("path", sorted(path for _, path in PROTECTED))
@pytest.mark.parametrize(("headers", "expected"), [
    ({"X-User-Id": " ", "X-User-Role": "admin"}, 401),
    ({"X-User-Id": "someone", "X-User-Role": "ADMIN"}, 403),
    ({"X-User-Id": "someone", "X-User-Role": "visitor"}, 403),
    ({"X-User-Id": "someone", "X-User-Role": "anonymous"}, 403),
])
def test_blank_identity_and_unknown_roles_are_refused_on_every_protected_route(
    path: str, headers: dict[str, str], expected: int,
) -> None:
    status = TestClient(create_app()).get(path, headers=headers).status_code

    # `overview` est aussi lu par les rôles du catalogue ; aucun des rôles testés ici n'en fait partie.
    assert status == expected
