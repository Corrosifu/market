"""Cas d'usage des promotions : poser ou retirer la remise en pourcentage de l'offre GBP d'un produit.

Pas de contrôle de propriété (ADR 0005) : `catalog_manager`, `seller` et `admin` sont des gestionnaires de catalogue
globaux, comme pour la modification d'un produit.
"""
from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from typing import Protocol

from market_catalog.application.products import require_catalog_writer
from market_catalog.domain.model import Offer, Product, ProductConflict, UnknownProduct
from market_catalog.domain.promotion import Promotion, check_promotion


class PromotionRepository(Protocol):
    """Ce que les cas d'usage de promotion demandent au dépôt (satisfait par `MongoCatalog`)."""

    def product_write_lock(self, product_id: str) -> AbstractAsyncContextManager[None]: ...

    async def find_product(self, product_id: str, *, include_archived: bool) -> Product | None: ...

    async def offers_by_product_ids(self, product_ids: Sequence[str]) -> dict[str, Offer]: ...

    async def set_gbp_promotion(self, product_id: str, promotion: Promotion | None) -> bool: ...


async def _editable_product(repo: PromotionRepository, product_id: str) -> Product:
    # L'appelant est déjà un gestionnaire de catalogue : les produits archivés lui sont visibles, comme au PATCH.
    product = await repo.find_product(product_id, include_archived=True)
    if product is None or product.deletion_previous_status is not None:
        raise UnknownProduct("produit inconnu")
    return product


async def set_promotion(
    repo: PromotionRepository, product_id: str, percent: object, starts_at: object, ends_at: object, *,
    role: str | None, user_id: str | None,
) -> Offer:
    require_catalog_writer(role, user_id)
    promotion = check_promotion(percent, starts_at, ends_at)
    async with repo.product_write_lock(product_id):
        product = await _editable_product(repo, product_id)
        offer = (await repo.offers_by_product_ids([product.id])).get(product.id)
        if offer is None or not await repo.set_gbp_promotion(product.id, promotion):
            raise ProductConflict("ce produit n'a pas d'offre GBP")
        return replace(offer, promotion=promotion)


async def clear_promotion(
    repo: PromotionRepository, product_id: str, *, role: str | None, user_id: str | None,
) -> None:
    """Idempotent : retirer une promotion absente (ou sur un produit sans offre GBP) réussit sans rien changer."""
    require_catalog_writer(role, user_id)
    async with repo.product_write_lock(product_id):
        product = await _editable_product(repo, product_id)
        await repo.set_gbp_promotion(product.id, None)
