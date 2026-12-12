"""GraphQL du catalogue (Strawberry), `POST /v1/catalog/graphql`.

- `products(category, first)` : mêmes bornes que le REST (`first` dans [1, MAX_PAGE_SIZE], catégorie simple).
- Le vendeur d'un produit passe par un DataLoader créé pour chaque requête : une seule lecture des vendeurs pour
  toute la page, au lieu d'une par produit (N+1). Le prix et le stock sont aussi chargés en groupe à la demande.
- Coût borné : profondeur, nombre de jetons et d'alias limités ; pas de GET (ni IDE), pas d'envoi de fichiers.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

import strawberry
from fastapi import Request
from graphql import GraphQLError
from market_catalog.api.rest import ProductIn, ProductPatchIn, get_categories, get_inventory, get_low_stock_threshold
from market_catalog.application.products import (
    Availability,
    CatalogRepository,
    ProductView,
    StockStatus,
    change_product_status,
    create_product,
    delete_product,
    effective_sku,
    get_product,
    product_image_url,
    read_stock_statuses,
    require_catalog_writer,
    update_product,
)
from market_catalog.application.products import list_products as list_products_use_case
from market_catalog.domain.model import (
    CatalogError,
    InvalidRequest,
    NotASeller,
    Offer,
    Product,
    ProductConflict,
    ProductCreationFailed,
    ProductManagementUnavailable,
    ProductRejected,
    ProductStatus,
    Seller,
    Unauthenticated,
    UnknownCategory,
    UnknownProduct,
    UnknownSeller,
)
from market_catalog.domain.promotion import effective_price
from market_catalog.settings import (
    DEFAULT_PAGE_SIZE,
    GRAPHQL_MAX_ALIASES,
    GRAPHQL_MAX_DEPTH,
    GRAPHQL_MAX_TOKENS,
    MAX_ATTRIBUTE_DEPTH,
    MAX_PAGE_SIZE,
)
from pydantic import BaseModel, ValidationError
from strawberry.dataloader import DataLoader
from strawberry.extensions import MaskErrors, MaxAliasesLimiter, MaxTokensLimiter, QueryDepthLimiter
from strawberry.fastapi import BaseContext, GraphQLRouter
from strawberry.scalars import JSON
from strawberry.types import Info

strawberry.enum(Availability)

_INVALID_VALUE = "Valeur invalide."
_INVALID_NUMBER = "Nombre invalide."
_OUT_OF_RANGE = "Valeur hors limites."
_VALIDATION_MESSAGES = {
    "string_pattern_mismatch": "Format invalide.",
    "string_too_short": "Valeur trop courte.",
    "string_too_long": "Valeur trop longue.",
    "missing": "Champ obligatoire.",
    "int_parsing": _INVALID_NUMBER,
    "int_parsing_size": _INVALID_NUMBER,
    "int_from_float": _INVALID_NUMBER,
    "int_type": _INVALID_NUMBER,
    "float_parsing": _INVALID_NUMBER,
    "float_type": _INVALID_NUMBER,
    "decimal_parsing": _INVALID_NUMBER,
    "decimal_type": _INVALID_NUMBER,
    "finite_number": _INVALID_NUMBER,
    "greater_than_equal": _OUT_OF_RANGE,
    "less_than_equal": _OUT_OF_RANGE,
    "extra_forbidden": "Champ non autorisé.",
}
_PRODUCT_VALIDATOR_MESSAGES = {
    "valeur nulle interdite",
    "nom d'attribut invalide",
    "entier d'attribut hors de 64 bits",
    f"attributs imbriqués sur plus de {MAX_ATTRIBUTE_DEPTH} niveaux",
}


class CatalogContext(BaseContext):
    def __init__(self, request: Request) -> None:
        super().__init__()
        self.catalog_request = request
        self.repo: CatalogRepository = request.app.state.catalog
        self.inventory = get_inventory(request)
        self.low_stock_threshold = get_low_stock_threshold(request)
        self.now = datetime.now(UTC)  # un seul instant par requête : tous les prix s'évaluent à la même date
        self.role = request.headers.get("X-User-Role")
        self.user_id = request.headers.get("X-User-Id")

        async def load_sellers(ids: list[str]) -> Sequence[Seller | None]:
            return await self.repo.sellers_by_ids(ids)

        async def load_offers(ids: list[str]) -> list[Offer | None]:
            offers = await self.repo.offers_by_product_ids(ids)
            return [offers.get(product_id) for product_id in ids]

        async def load_stock(products: list[tuple[str, str | None]]) -> list[StockStatus]:
            missing = list(dict.fromkeys(product_id for product_id, sku in products if sku is None))
            offers = dict(zip(missing, await self.offer_loader.load_many(missing), strict=True)) if missing else {}
            product_skus = [effective_sku(sku, offers.get(product_id)) for product_id, sku in products]
            skus = list(dict.fromkeys(sku for sku in product_skus if sku is not None))
            stock = await read_stock_statuses(self.inventory, skus, low_stock_threshold=self.low_stock_threshold)
            return [StockStatus() if sku is None else stock[sku] for sku in product_skus]

        self.seller_loader: DataLoader[str, Seller | None] = DataLoader(load_fn=load_sellers)
        self.offer_loader: DataLoader[str, Offer | None] = DataLoader(load_fn=load_offers)
        self.stock_loader: DataLoader[tuple[str, str | None], StockStatus] = DataLoader(
            load_fn=load_stock, max_batch_size=MAX_PAGE_SIZE,
        )


@strawberry.type(name="Seller")
class SellerType:
    id: strawberry.ID
    name: str


@strawberry.type(name="Price")
class PriceType:
    amount: str  # prix à payer en ce moment, remise comprise
    currency: str
    list_amount: str | None  # prix catalogue, seulement pendant une promotion
    discount_percent: int | None
    promotion_ends_at: datetime | None


@strawberry.type(name="ProductImage")
class ProductImageType:
    url: str
    width: int
    height: int


@strawberry.type(name="Product")
class ProductType:
    id: strawberry.ID
    title: str
    category: str
    description: str | None
    seller_id: strawberry.ID
    attributes: JSON
    stored_sku: strawberry.Private[str | None]
    status: str
    images: list[ProductImageType]
    known_view: strawberry.Private[ProductView | None] = None

    @strawberry.field
    async def sku(self, info: Info[CatalogContext, None]) -> str | None:
        if self.stored_sku is not None:
            return self.stored_sku
        return effective_sku(self.stored_sku, await self._offer(info.context))

    @strawberry.field
    async def seller(self, info: Info[CatalogContext, None]) -> SellerType | None:
        seller = await info.context.seller_loader.load(str(self.seller_id))
        return None if seller is None else SellerType(id=strawberry.ID(seller.id), name=seller.name)

    @strawberry.field
    async def price(self, info: Info[CatalogContext, None]) -> PriceType | None:
        offer = await self._offer(info.context)
        if offer is None:
            return None
        price = effective_price(offer, info.context.now)
        return PriceType(amount=price.amount, currency=offer.currency, list_amount=price.list_amount,
                         discount_percent=price.percent, promotion_ends_at=price.ends_at)

    async def _offer(self, context: CatalogContext) -> Offer | None:
        return self.known_view.offer if self.known_view else await context.offer_loader.load(str(self.id))

    @strawberry.field
    async def in_stock(self, info: Info[CatalogContext, None]) -> bool | None:
        return (await self._stock(info.context)).in_stock

    @strawberry.field
    async def availability(self, info: Info[CatalogContext, None]) -> Availability | None:
        return (await self._stock(info.context)).availability

    async def _stock(self, context: CatalogContext) -> StockStatus:
        if self.known_view is not None:
            return self.known_view.stock
        return await context.stock_loader.load((str(self.id), self.stored_sku))

    @classmethod
    def of(cls, product: Product, *, known_view: ProductView | None = None) -> ProductType:
        return cls(id=strawberry.ID(product.id), title=product.title, category=product.category,
                   description=product.description, seller_id=strawberry.ID(product.seller_id),
                   attributes=JSON(dict(product.attributes)), stored_sku=product.sku,
                   status=product.status, known_view=known_view,
                   images=[ProductImageType(url=product_image_url(image.key), width=image.width, height=image.height)
                           for image in product.images])


def graphql_error(err: CatalogError) -> GraphQLError:
    if isinstance(err, Unauthenticated):
        code = "UNAUTHENTICATED"
    elif isinstance(err, (NotASeller, UnknownSeller)):
        code = "FORBIDDEN"
    elif isinstance(err, (ProductCreationFailed, ProductManagementUnavailable)):
        code = "SERVICE_UNAVAILABLE"
    elif isinstance(err, ProductConflict):
        code = "CONFLICT"
    else:
        code = "BAD_USER_INPUT"
    return GraphQLError(str(err), extensions={"code": code})


def _invalid_product(issues: Iterable[tuple[str, str]]) -> GraphQLError:
    fields: list[dict[str, str]] = []
    extensions: dict[str, Any] = {"code": "BAD_USER_INPUT", "fields": fields}
    seen: set[tuple[str, str]] = set()
    for path, message in issues:
        path = path[:80]
        if (path, message) in seen:
            continue
        if len(fields) == 20:
            extensions["truncated"] = True
            break
        seen.add((path, message))
        fields.append({"path": path, "message": message})
    return GraphQLError("Produit invalide.", extensions=extensions)


def _validate_input[Model: BaseModel](model: type[Model], values: dict[str, Any]) -> Model:
    try:
        return model.model_validate(values)
    except ValidationError as err:
        fields = []
        for issue in err.errors(include_input=False, include_url=False):
            root, *nested = issue["loc"] or ("",)
            path = str(root)
            kind = issue["type"]
            validator_error = issue.get("ctx", {}).get("error") if kind == "value_error" else None
            message = _VALIDATION_MESSAGES.get(kind, _INVALID_VALUE)
            if isinstance(validator_error, ValueError) and str(validator_error) in _PRODUCT_VALIDATOR_MESSAGES:
                message = str(validator_error)
            if root == "attributes":
                cause = getattr(validator_error, "__cause__", None)
                if isinstance(cause, InvalidRequest) and cause.path:
                    path = cause.path
                elif nested and isinstance(nested[0], str) and nested[0] != "[key]":
                    path = f"attributes.{nested[0]}"
            fields.append((path, message))
        raise _invalid_product(fields) from err


def _product_write_error(err: CatalogError) -> GraphQLError:
    if isinstance(err, InvalidRequest):
        return _invalid_product([(err.path or "attributes", str(err))])
    if isinstance(err, UnknownCategory):
        return _invalid_product([("category", "Catégorie sans schéma.")])
    if isinstance(err, ProductRejected):
        return _invalid_product((path, "Le produit ne respecte pas le schéma de sa catégorie.") for path in err.paths)
    return graphql_error(err)


@strawberry.type
class Query:
    @strawberry.field
    async def products(
        self, info: Info[CatalogContext, None], category: str | None = None,
        first: int = DEFAULT_PAGE_SIZE, include_archived: bool = False, promoted: bool = False,
    ) -> list[ProductType]:
        context = info.context
        try:
            products = await list_products_use_case(
                context.repo, category=category, first=first, max_page_size=MAX_PAGE_SIZE,
                include_archived=include_archived, role=context.role, user_id=context.user_id,
                promoted=promoted, now=context.now,
            )
        except CatalogError as err:
            raise graphql_error(err) from err
        return [ProductType.of(product) for product in products]

    @strawberry.field
    async def product(self, info: Info[CatalogContext, None], id: strawberry.ID) -> ProductType | None:
        context = info.context
        try:
            product = await get_product(context.repo, str(id), role=context.role, user_id=context.user_id)
        except UnknownProduct:
            return None
        return ProductType.of(product)


@strawberry.input
class ProductInput:
    title: str
    category: str
    price_gbp: str
    initial_stock: int
    description: str | None = None
    attributes: JSON = strawberry.field(default_factory=dict)


@strawberry.input
class ProductPatchInput:
    title: str | None = strawberry.UNSET
    category: str | None = strawberry.UNSET
    description: str | None = strawberry.UNSET
    price_gbp: str | None = strawberry.UNSET
    attributes: JSON | None = strawberry.UNSET


@strawberry.type
class ProductState:
    id: strawberry.ID
    status: str


async def _change_status(context: CatalogContext, id: strawberry.ID, status: ProductStatus) -> ProductState:
    try:
        product = await change_product_status(
            context.repo, context.inventory, str(id), status, role=context.role, user_id=context.user_id,
        )
    except CatalogError as err:
        raise graphql_error(err) from err
    return ProductState(id=strawberry.ID(product.id), status=product.status)


@strawberry.type
class Mutation:
    @strawberry.mutation
    async def create_product(self, info: Info[CatalogContext, None], input: ProductInput) -> ProductType:
        context = info.context
        try:
            require_catalog_writer(context.role, context.user_id)
            body = _validate_input(ProductIn, {
                "title": input.title, "category": input.category, "description": input.description,
                "price_gbp": input.price_gbp, "initial_stock": input.initial_stock, "attributes": input.attributes,
            })
            view = await create_product(
                context.repo, context.inventory, body.to_draft(), role=context.role, user_id=context.user_id,
                categories=get_categories(context.catalog_request), now=datetime.now(UTC),
                low_stock_threshold=context.low_stock_threshold,
            )
        except CatalogError as err:
            raise _product_write_error(err) from err
        return ProductType.of(view.product, known_view=view)

    @strawberry.mutation
    async def update_product(
        self, info: Info[CatalogContext, None], id: strawberry.ID, input: ProductPatchInput,
    ) -> ProductType:
        context = info.context
        try:
            require_catalog_writer(context.role, context.user_id)
            body = _validate_input(ProductPatchIn, {
                key: value for key, value in vars(input).items() if value is not strawberry.UNSET
            })
            view = await update_product(
                context.repo, context.inventory, str(id), body.to_patch(), role=context.role, user_id=context.user_id,
                categories=get_categories(context.catalog_request), now=datetime.now(UTC),
                low_stock_threshold=context.low_stock_threshold,
            )
        except CatalogError as err:
            raise _product_write_error(err) from err
        return ProductType.of(view.product, known_view=view)

    @strawberry.mutation
    async def archive_product(self, info: Info[CatalogContext, None], id: strawberry.ID) -> ProductState:
        return await _change_status(info.context, id, "inactive")

    @strawberry.mutation
    async def restore_product(self, info: Info[CatalogContext, None], id: strawberry.ID) -> ProductState:
        return await _change_status(info.context, id, "active")

    @strawberry.mutation
    async def delete_product(self, info: Info[CatalogContext, None], id: strawberry.ID) -> bool:
        context = info.context
        try:
            await delete_product(
                context.repo, context.inventory, str(id), role=context.role, user_id=context.user_id,
            )
        except CatalogError as err:
            raise graphql_error(err) from err
        return True


def is_internal_error(error: GraphQLError) -> bool:
    """Masquée : une exception non prévue (base, bug), qui peut révéler l'infrastructure. Laissées lisibles : les
    erreurs d'entrée (syntaxe, type, limites) et les `GraphQLError` levées volontairement par les résolveurs."""
    return error.original_error is not None and not isinstance(error.original_error, GraphQLError)


# Fabriques : Strawberry construit une extension neuve à chaque requête.
schema = strawberry.Schema(query=Query, mutation=Mutation, extensions=[
    lambda: QueryDepthLimiter(max_depth=GRAPHQL_MAX_DEPTH),
    lambda: MaxTokensLimiter(max_token_count=GRAPHQL_MAX_TOKENS),
    lambda: MaxAliasesLimiter(max_alias_count=GRAPHQL_MAX_ALIASES),
    lambda: MaskErrors(should_mask_error=is_internal_error, error_message="Erreur interne."),
])


async def get_context(request: Request) -> CatalogContext:
    return CatalogContext(request)


def graphql_router() -> GraphQLRouter[Any, None]:
    return GraphQLRouter(schema, prefix="/v1/catalog/graphql", graphql_ide=None, allow_queries_via_get=False,
                         context_getter=get_context, tags=["catalogue"])
