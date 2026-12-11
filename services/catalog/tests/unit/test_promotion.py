"""Règle de la promotion en pourcentage : validation des bornes et calcul du prix effectif, sans base ni réseau."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from market_catalog.domain.model import InvalidRequest, Offer
from market_catalog.domain.promotion import Promotion, check_promotion, effective_cents, effective_price, is_active

START = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
END = START + timedelta(days=7)


def promotion(percent: int = 20) -> Promotion:
    return Promotion(percent=percent, starts_at=START, ends_at=END)


def offer(cents: int = 1250, **fields: Any) -> Offer:
    return Offer(id="o1", product_id="p1", seller_id="s1", price_cents=cents, currency="GBP", created_at=START,
                 **fields)


@pytest.mark.parametrize(("list_cents", "percent", "expected"), [
    (1000, 25, 750),  # nominal
    (1250, 1, 1238),  # 1237,5 arrondi à la moitié supérieure
    (1250, 90, 125),  # borne haute
    (5, 50, 3),  # 2,5 arrondi à la moitié supérieure
    (1, 90, 1),  # plancher à 1 centime : jamais un prix nul
    (0, 50, 0),  # un prix catalogue nul reste nul
])
def test_effective_cents_rounds_half_up_with_a_floor_of_one_cent(list_cents: int, percent: int, expected: int) -> None:
    assert effective_cents(list_cents, promotion(percent), START) == expected


def test_promotion_is_active_from_its_start_included_to_its_end_excluded() -> None:
    p = promotion()

    assert not is_active(p, START - timedelta(microseconds=1))
    assert is_active(p, START)
    assert is_active(p, END - timedelta(microseconds=1))
    assert not is_active(p, END)
    assert effective_cents(1000, p, END) == 1000
    assert effective_cents(1000, None, START) == 1000


def test_effective_price_exposes_the_list_price_only_while_the_discount_applies() -> None:
    discounted = effective_price(offer(promotion=promotion(20)), START)
    expired = effective_price(offer(promotion=promotion(20)), END)
    plain = effective_price(offer(), START)

    assert (discounted.amount_cents, discounted.amount, discounted.list_amount, discounted.percent,
            discounted.ends_at) == (1000, "10.00", "12.50", 20, END)
    for price in (expired, plain):
        assert (price.amount_cents, price.amount, price.list_amount, price.percent, price.ends_at) == (
            1250, "12.50", None, None, None)


@pytest.mark.parametrize(("percent", "starts_at", "ends_at", "path"), [
    (0, START, END, "percent"),
    (91, START, END, "percent"),
    (True, START, END, "percent"),
    (10.0, START, END, "percent"),
    ("10", START, END, "percent"),
    (10, START, START, "ends_at"),
    (10, END, START, "ends_at"),
    (10, datetime(2026, 12, 1), END, "starts_at"),
    (10, START, datetime(2026, 12, 8), "ends_at"),
])
def test_check_promotion_refuses_out_of_range_and_ambiguous_input(
    percent: Any, starts_at: Any, ends_at: Any, path: str,
) -> None:
    with pytest.raises(InvalidRequest) as refused:
        check_promotion(percent, starts_at, ends_at)

    assert refused.value.path == path


def test_check_promotion_accepts_the_bounds_and_normalises_dates_to_utc() -> None:
    paris = timezone(timedelta(hours=1))

    low = check_promotion(1, START.astimezone(paris), END.astimezone(paris))
    high = check_promotion(90, START, END)

    assert (low.percent, low.starts_at, low.ends_at, low.starts_at.utcoffset()) == (1, START, END, timedelta(0))
    assert high.percent == 90
