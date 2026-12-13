import pytest
from market_order.application.order_titles import with_titles
from market_order.domain.models import CatalogUnavailable


class FakeCatalog:
    def __init__(self, titles=None, error=None):
        self.known, self.error, self.calls = titles or {}, error, []

    async def titles(self, skus):
        self.calls.append(tuple(skus))
        if self.error:
            raise self.error
        return {sku: self.known[sku] for sku in skus if sku in self.known}


ORDER = {"id": "o1", "lines": [{"sku": "A", "quantity": 1}, {"sku": "B", "quantity": 2}]}


@pytest.mark.anyio
async def test_titles_are_added_with_a_single_catalog_call():
    catalog = FakeCatalog({"A": "Housses de siège"})
    result = await with_titles(ORDER, catalog)
    assert catalog.calls == [("A", "B")]
    assert [line["title"] for line in result["lines"]] == ["Housses de siège", None]
    assert "title" not in ORDER["lines"][0]


@pytest.mark.anyio
async def test_order_is_served_without_titles_when_the_catalog_is_down():
    result = await with_titles(ORDER, FakeCatalog(error=CatalogUnavailable("down")))
    assert [line["title"] for line in result["lines"]] == [None, None]
    assert result["id"] == "o1"
