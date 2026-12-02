import pytest
from market_delivery.seed import seed


@pytest.mark.anyio
async def test_seed_is_refused_outside_local(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")

    def forbidden(*args, **kwargs):
        pytest.fail("Le seed ne doit ouvrir aucune connexion hors local")

    monkeypatch.setattr("market_delivery.seed.create_engine", forbidden)
    with pytest.raises(RuntimeError, match="hors ENVIRONMENT=local"):
        await seed()
