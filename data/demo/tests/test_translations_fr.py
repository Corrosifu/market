"""Paquet v3.1 : titres et descriptions en français, nom source conservé pour reconnaître les non-produits."""
from pathlib import Path

from data.demo.dataset import CatalogData, product_document, read_translations

PRODUCT = {"_id": "PRD_x", "name": "PACKING CHARGE", "category_id": "other_gifts", "seller_ids": ["SELLER_SYN_001"],
           "attributes": {}, "provenance_kind": "synthetic_catalogue", "synthetic_brand": "Norvale"}
FR = {"product_id": "PRD_x", "name_fr": "Frais d'emballage", "description_fr": "Fiche synthétique."}


def test_titre_et_description_viennent_de_la_table() -> None:
    document = product_document(PRODUCT, FR)
    assert document["title"] == "Frais d'emballage"
    assert document["description"] == "Fiche synthétique."


def test_sans_table_le_nom_source_reste_le_titre() -> None:
    document = product_document(PRODUCT)
    assert document["title"] == "PACKING CHARGE" and "description" not in document


def test_non_produit_reconnu_par_le_nom_source_traduit(tmp_path: Path) -> None:
    document = product_document(PRODUCT, FR)
    data = CatalogData({"products": [document]}, (), 0, {"PRD_x": "PACKING CHARGE"})
    data.attach_images({"PRD_x": ["photo"]})  # type: ignore[list-item]
    assert "images" not in document


def test_table_absente_donne_un_dictionnaire_vide(tmp_path: Path) -> None:
    assert read_translations(tmp_path) == {}