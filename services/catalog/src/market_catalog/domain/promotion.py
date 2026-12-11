"""Promotion en pourcentage portée par l'offre GBP : une remise par offre, sans cumul ni code promo.

Le prix catalogue (`Offer.price_cents`) n'est jamais modifié : le prix effectif se calcule à la lecture, à un instant
donné, ce qui évite toute tâche de fond pour terminer une promotion.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from market_catalog.domain.model import InvalidRequest, Offer, format_cents

MIN_PROMOTION_PERCENT = 1
MAX_PROMOTION_PERCENT = 90


@dataclass(frozen=True)
class Promotion:
    percent: int
    starts_at: datetime
    ends_at: datetime


@dataclass(frozen=True)
class EffectivePrice:
    """Prix à payer. `list_cents`, `percent` et `ends_at` ne sont renseignés que si une remise s'applique."""

    amount_cents: int
    list_cents: int | None = None
    percent: int | None = None
    ends_at: datetime | None = None

    @property
    def amount(self) -> str:
        return format_cents(self.amount_cents)

    @property
    def list_amount(self) -> str | None:
        return None if self.list_cents is None else format_cents(self.list_cents)


def _aware_utc(value: object, path: str) -> datetime:
    # Une date sans fuseau est ambiguë : on la refuse plutôt que de supposer le fuseau du serveur.
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise InvalidRequest(f"{path} doit être une date avec fuseau horaire", path=path)
    return value.astimezone(UTC)


def check_promotion(percent: object, starts_at: object, ends_at: object) -> Promotion:
    # bool est un int en Python : True ne doit pas valoir 1.
    if (isinstance(percent, bool) or not isinstance(percent, int)
            or not MIN_PROMOTION_PERCENT <= percent <= MAX_PROMOTION_PERCENT):
        raise InvalidRequest(
            f"percent doit être un entier entre {MIN_PROMOTION_PERCENT} et {MAX_PROMOTION_PERCENT}", path="percent")
    start = _aware_utc(starts_at, "starts_at")
    end = _aware_utc(ends_at, "ends_at")
    if end <= start:
        raise InvalidRequest("ends_at doit être postérieure à starts_at", path="ends_at")
    return Promotion(percent=percent, starts_at=start, ends_at=end)


def is_active(promotion: Promotion, now: datetime) -> bool:
    """Début inclus, fin exclue."""
    return promotion.starts_at <= now < promotion.ends_at


def effective_cents(list_cents: int, promotion: Promotion | None, now: datetime) -> int:
    if promotion is None or not is_active(promotion, now):
        return list_cents
    discounted = (list_cents * (100 - promotion.percent) + 50) // 100  # moitié supérieure, en entiers
    return max(1, discounted) if list_cents > 0 else 0  # une remise ne rend jamais un article gratuit


def effective_price(offer: Offer, now: datetime) -> EffectivePrice:
    promotion = offer.promotion
    if promotion is None or not is_active(promotion, now):
        return EffectivePrice(amount_cents=offer.price_cents)
    return EffectivePrice(amount_cents=effective_cents(offer.price_cents, promotion, now),
                          list_cents=offer.price_cents, percent=promotion.percent, ends_at=promotion.ends_at)
