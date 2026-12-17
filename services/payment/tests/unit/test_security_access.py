"""Sécurité de payment : aucune route protégée, une route interne qui ne lit aucune identité."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from market_payment.domain.model import Payment, Status
from market_payment.main import create_app


def test_openapi_has_no_security_scheme_and_marks_the_payment_route_as_internal() -> None:
    document = create_app().openapi()
    operations = {(method, path) for path, item in document["paths"].items() for method in item}

    assert operations == {("get", "/healthz"), ("get", "/readyz"), ("post", "/v1/payments")}, (
        "route nouvelle : décider si elle est protégée (securitySchemes, gardes de rôle) ou interne"
    )
    assert "securitySchemes" not in document.get("components", {})
    assert all("security" not in item[method] for item in document["paths"].values() for method in item)
    assert "Route interne" in document["paths"]["/v1/payments"]["post"]["description"]


@pytest.mark.parametrize("headers", [{}, {"X-User-Id": "shopper", "X-User-Role": "client"}])
def test_payment_capture_reads_no_identity_so_the_gateway_404_is_its_only_barrier(headers: dict[str, str]) -> None:
    """Défaut de défense en profondeur, voir `docs/preuves/securite-matrice.md`.

    Le service ne contrôle ni l'identité ni le rôle sur `POST /v1/payments` : seul le gateway le protège (404,
    `location = /v1/payments`). Si ce test passe au rouge parce qu'un contrôle de compte de service a été ajouté,
    le remplacer par des tests 401 et 403 (et envoyer `X-User-Role: service_account` depuis order).
    """
    app = create_app()
    capture = AsyncMock(return_value=Payment("PAY_1", Status.CAPTURED))
    app.state.payments = SimpleNamespace(capture=capture)
    app.state.environment = "production"

    response = TestClient(app).post(
        "/v1/payments", json={"order_id": "ORD_1", "amount": "10.00", "currency": "GBP"},
        headers={"Idempotency-Key": "ORD_1", **headers},
    )

    assert response.status_code == 201, response.text
    capture.assert_awaited_once()
