"""Modèle du catalogue et règles d'entrée, sans dépendance d'infrastructure."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, TypedDict

if TYPE_CHECKING:  # `promotion` importe ce module : l'import réel ferait une boucle
    from market_catalog.domain.promotion import Promotion

PRICE_GBP_PATTERN = r"^[0-9]{1,17}\.[0-9]{2}$"
MAX_PRICE_CENTS = 2**63 - 1
MAX_INITIAL_STOCK = 2**31 - 1
PRODUCT_IMAGE_KEY_PATTERN = r"[A-Za-z0-9][A-Za-z0-9_-]*"
MAX_PRODUCT_IMAGE_KEY_LENGTH = 64
MIN_PRODUCT_IMAGE_DIMENSION = 1
MAX_PRODUCT_IMAGE_DIMENSION = 512
_PRODUCT_IMAGE_KEY_RE = re.compile(PRODUCT_IMAGE_KEY_PATTERN)
ProductStatus = Literal["active", "inactive"]


class ProductFields(TypedDict, total=False):
    title: str
    category: str
    description: str | None
    attributes: dict[str, Any]

# Nom de catégorie : celui du fichier `schemas/<categorie>.json`. Une chaîne simple, jamais un opérateur MongoDB.
CATEGORY_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
_CATEGORY_RE = re.compile(CATEGORY_PATTERN)


class CatalogError(Exception):
    """Erreur métier du catalogue, traduite en code HTTP ou en erreur GraphQL par l'API."""


class InvalidRequest(CatalogError):
    """Entrée hors des bornes ou mal formée."""

    def __init__(self, message: str, *, path: str | None = None) -> None:
        super().__init__(message)
        self.path = path


class Unauthenticated(CatalogError):
    """Identité absente."""


class NotASeller(CatalogError):
    """Le rôle ne permet pas d'écrire dans le catalogue."""


class ProductCreationFailed(CatalogError):
    """La saga de création n'a pas pu publier le produit."""


class ProductManagementUnavailable(CatalogError):
    """Une dépendance empêche une opération de gestion."""


class ProductConflict(CatalogError):
    """L'état du produit ou de son stock interdit l'opération."""


class StockDeletionConflict(Exception):
    """L'inventaire refuse de supprimer un SKU déjà réservé."""


class UnknownProduct(CatalogError):
    """Le produit est absent ou invisible de l'appelant."""


class UnknownSeller(CatalogError):
    """Aucun vendeur ne correspond à l'utilisateur habilité à écrire."""


class UnknownCategory(CatalogError):
    """Aucun schéma n'existe pour cette catégorie."""


class ProductRejected(CatalogError):
    """Le document ne respecte pas le schéma de sa catégorie (refus du validateur MongoDB)."""

    def __init__(self, message: str, *, paths: tuple[str, ...] = ("attributes",)) -> None:
        super().__init__(message)
        self.paths = paths


@dataclass(frozen=True)
class Seller:
    id: str
    name: str


@dataclass(frozen=True)
class ProductImage:
    key: str
    width: int
    height: int

    def __post_init__(self) -> None:
        if (
            not isinstance(self.key, str)
            or len(self.key) > MAX_PRODUCT_IMAGE_KEY_LENGTH
            or not _PRODUCT_IMAGE_KEY_RE.fullmatch(self.key)
        ):
            raise ValueError("Clé d’image invalide")
        if any(
            not isinstance(value, int) or isinstance(value, bool)
            or not MIN_PRODUCT_IMAGE_DIMENSION <= value <= MAX_PRODUCT_IMAGE_DIMENSION
            for value in (self.width, self.height)
        ):
            raise ValueError("Dimensions d’image invalides")


@dataclass(frozen=True)
class Product:
    id: str
    title: str
    category: str
    seller_id: str
    created_at: datetime
    attributes: Mapping[str, Any] = field(default_factory=dict)
    description: str | None = None
    sku: str | None = None
    status: ProductStatus = "active"
    deletion_previous_status: ProductStatus | None = None
    images: tuple[ProductImage, ...] = ()
    showcase: bool = False  # mis en vitrine : listé en premier (ADR 0016) ; absent du document quand faux


@dataclass(frozen=True)
class Offer:
    id: str
    product_id: str
    seller_id: str
    price_cents: int
    currency: str
    created_at: datetime
    promotion: Promotion | None = None  # une seule remise par offre, jamais cumulée

    @property
    def amount(self) -> str:
        """Prix catalogue (de liste) ; le prix effectif, remise comprise, vient de `effective_price`."""
        return format_cents(self.price_cents)


def format_cents(cents: int) -> str:
    units, rest = divmod(cents, 100)
    return f"{units}.{rest:02d}"


def price_in_cents(value: str) -> int:
    if not re.fullmatch(PRICE_GBP_PATTERN, value):
        raise InvalidRequest("price_gbp doit être une chaîne décimale à deux décimales", path="price_gbp")
    cents = int(value.replace(".", ""))
    if not 0 < cents <= MAX_PRICE_CENTS:
        raise InvalidRequest("price_gbp doit être positif et représentable en centimes", path="price_gbp")
    return cents


def is_valid_category_name(name: object) -> bool:
    return isinstance(name, str) and _CATEGORY_RE.fullmatch(name) is not None


def check_category(category: object) -> str:
    if not isinstance(category, str) or _CATEGORY_RE.fullmatch(category) is None:
        raise InvalidRequest("catégorie invalide", path="category")
    return category


def check_page_size(first: object, maximum: int) -> int:
    # bool est un int en Python : True ne doit pas valoir 1.
    if isinstance(first, bool) or not isinstance(first, int) or not 1 <= first <= maximum:
        raise InvalidRequest(f"first doit être un entier entre 1 et {maximum}")
    return first


INT64_MIN, INT64_MAX = -(2**63), 2**63 - 1


def check_attributes(attributes: object, max_depth: int) -> None:
    """Refuse des attributs qu'on ne peut ni stocker ni interroger sans risque :
    clés en forme d'opérateur ou de chemin MongoDB (`$…`, `a.b`), imbrication au-delà de `max_depth` niveaux
    (`attributes` compris), entiers hors de 64 bits (non encodables en BSON)."""

    def walk(value: object, depth: int, path: str) -> None:
        if isinstance(value, Mapping | list):
            if depth > max_depth:
                raise InvalidRequest(f"attributs imbriqués sur plus de {max_depth} niveaux", path=path)
            items = value.items() if isinstance(value, Mapping) else enumerate(value)
            for key, item in items:
                if isinstance(value, Mapping) and (not isinstance(key, str) or not key or key.startswith("$")
                                                   or "." in key or "\x00" in key):
                    raise InvalidRequest("nom d'attribut invalide", path=path)
                field_path = f"attributes.{key}" if depth == 1 and isinstance(key, str) else path
                walk(item, depth + 1, field_path)
        elif isinstance(value, int) and not isinstance(value, bool) and not INT64_MIN <= value <= INT64_MAX:
            raise InvalidRequest("entier d'attribut hors de 64 bits", path=path)

    walk(attributes, 1, "attributes")
