"""Images des six livres de fixtures : clés du paquet d'images, aucune autre catégorie touchée."""
from __future__ import annotations

from market_catalog.application.fixtures import FIXTURE_PRODUCTS
from market_catalog.domain.model import ProductImage

BOOK_KEYS = {
    "1984": "livre-1984_0", "Dune": "livre-dune_0", "L'Étranger": "livre-etranger_0", "Germinal": "livre-germinal_0",
    "Les Misérables": "livre-miserables_0", "Le Petit Prince": "livre-petit-prince_0",
}


def test_the_six_fixture_books_carry_their_cover_image() -> None:
    books = {p.title: p for p in FIXTURE_PRODUCTS if p.category == "books"}
    assert {title: [image.key for image in p.images] for title, p in books.items()} == {
        title: [key] for title, key in BOOK_KEYS.items()}
    assert all(p.images == (ProductImage(key=BOOK_KEYS[title], width=330, height=440),) for title, p in books.items())


def test_other_fixtures_stay_without_image() -> None:
    assert all(not p.images for p in FIXTURE_PRODUCTS if p.category != "books")


def test_fixture_image_urls_follow_the_public_scheme() -> None:
    from market_catalog.application.products import product_image_url

    urls = {product_image_url(image.key) for p in FIXTURE_PRODUCTS for image in p.images}
    assert urls == {f"/images/{key}.webp" for key in BOOK_KEYS.values()}
