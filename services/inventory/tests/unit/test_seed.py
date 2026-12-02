import pytest
from market_inventory.seed import seed


@pytest.mark.anyio
async def test_seed_is_refused_outside_local(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")

    def forbidden(*args, **kwargs):
        pytest.fail("Le seed doit refuser avant tout accès à la base")

    monkeypatch.setattr("market_inventory.seed.create_engine", forbidden)
    with pytest.raises(RuntimeError, match="hors ENVIRONMENT=local"):
        await seed()
