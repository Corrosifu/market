import pytest
from market_delivery.config import Settings
from pydantic import ValidationError


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        pytest.param({"PROMISE_P90_HOURS": "72"}, "PROMISE_P90_HOURS", id="p90-inferieur-au-p50"),
        pytest.param({"PROMISE_BASIS_LABEL": "Colis réels"}, "synthétique", id="libelle-sans-synthetique"),
    ],
)
def test_invalid_promise_settings_are_refused_at_startup(monkeypatch, overrides, error):
    variables = {
        "DELIVERY_DB_PASSWORD": "mot-de-passe-de-test",
        "PROMISE_P50_HOURS": "73",
        "PROMISE_P90_HOURS": "148",
        "PROMISE_BASIS_N": "1262",
        "PROMISE_BASIS_LABEL": "Colis synthétiques du jeu v3.1",
    }
    for name, value in (variables | overrides).items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError, match=error):
        Settings.model_validate({})
