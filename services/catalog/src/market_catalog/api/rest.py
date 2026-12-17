"""Routes REST du catalogue, sous `/v1/catalog`.

`X-User-Role` et `X-User-Id` sont posés par NGINX après `auth_request` (valeurs du client écrasées) ; le service
leur fait confiance uniquement parce qu'aucun de ses ports n'est publié hors du réseau compose.
"""
from __future__ import annotations

from collections.abc import Callable, Coroutine, Mapping
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import Response
from fastapi.routing import APIRoute
from fastapi.security import HTTPBearer
from market_catalog.application.products import (
    Availability,
    CatalogInventory,
    CatalogRepository,
    ProductDraft,
    ProductPatch,
    ProductView,
    change_product_status,
    create_product,
    delete_product,
    get_product,
    list_products,
    prices_by_sku,
    product_image_url,
    product_views,
    require_catalog_writer,
    update_product,
)
from market_catalog.application.promotions import PromotionRepository, clear_promotion, set_promotion
from market_catalog.domain.model import (
    CATEGORY_PATTERN,
    MAX_INITIAL_STOCK,
    MAX_PRODUCT_IMAGE_DIMENSION,
    MIN_PRODUCT_IMAGE_DIMENSION,
    PRICE_GBP_PATTERN,
    InvalidRequest,
    ProductStatus,
    check_attributes,
)
from market_catalog.domain.promotion import (
    MAX_PROMOTION_PERCENT,
    MIN_PROMOTION_PERCENT,
    EffectivePrice,
    Promotion,
    effective_price,
    is_active,
)
from market_catalog.settings import (
    DEFAULT_PAGE_SIZE,
    MAX_ATTRIBUTE_DEPTH,
    MAX_PAGE_SIZE,
    MAX_PRICE_BATCH_SIZE,
    MAX_SEARCH_LENGTH,
    MAX_SEARCH_TERMS,
    MAX_SKU_LENGTH,
    MAX_SKUS_QUERY_LENGTH,
)
from market_common.roles import INTERNAL_READERS, has_role
from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator
from pydantic.json_schema import SkipJsonSchema


class ProductIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    category: str = Field(pattern=CATEGORY_PATTERN)
    description: str | None = Field(default=None, max_length=2000)
    price_gbp: str = Field(pattern=PRICE_GBP_PATTERN, description="Prix strictement positif en GBP, à deux décimales.")
    initial_stock: int = Field(strict=True, ge=0, le=MAX_INITIAL_STOCK)
    attributes: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("attributes")
    @classmethod
    def attributes_are_storable(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        try:
            check_attributes(value, MAX_ATTRIBUTE_DEPTH)
        except InvalidRequest as err:
            raise ValueError(str(err)) from err
        return value

    def to_draft(self) -> ProductDraft:
        return ProductDraft(title=self.title, category=self.category, price_gbp=self.price_gbp,
                            initial_stock=self.initial_stock, attributes=self.attributes, description=self.description)


class PriceOut(BaseModel):
    amount: str = Field(description="Prix à payer en ce moment : remise comprise si une promotion est active.")
    currency: str
    list_amount: str | None = Field(default=None, description="Prix catalogue, seulement pendant une promotion.")
    discount_percent: int | None = Field(default=None, description="Remise en cours, en pourcentage.")
    promotion_ends_at: datetime | None = Field(default=None, description="Fin (exclue) de la promotion en cours.")

    @classmethod
    def of(cls, price: EffectivePrice, currency: str) -> PriceOut:
        return cls(amount=price.amount, currency=currency, list_amount=price.list_amount,
                   discount_percent=price.percent, promotion_ends_at=price.ends_at)


class PriceItemOut(BaseModel):
    sku: str
    title: str
    amount: str = Field(description="Prix à payer en ce moment : remise comprise si une promotion est active.")
    currency: Literal["GBP"]
    list_amount: str | None = Field(default=None, description="Prix catalogue, seulement pendant une promotion.")
    discount_percent: int | None = Field(default=None, description="Remise en cours, en pourcentage.")
    promotion_ends_at: datetime | None = Field(default=None, description="Fin (exclue) de la promotion en cours.")


class PriceBatchOut(BaseModel):
    items: list[PriceItemOut]


class ProductPatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | SkipJsonSchema[None] = Field(default=None, min_length=1, max_length=200)
    category: Annotated[str, Field(pattern=CATEGORY_PATTERN)] | SkipJsonSchema[None] = None
    description: str | None = Field(default=None, max_length=2000)
    price_gbp: Annotated[str, Field(pattern=PRICE_GBP_PATTERN)] | SkipJsonSchema[None] = None
    attributes: dict[str, JsonValue] | SkipJsonSchema[None] = None

    @field_validator("title", "category", "price_gbp", "attributes", mode="before")
    @classmethod
    def reject_null(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("valeur nulle interdite")
        return value

    def to_patch(self) -> ProductPatch:
        return ProductPatch(title=self.title, category=self.category, description=self.description,
                            replace_description="description" in self.model_fields_set,
                            attributes=self.attributes, price_gbp=self.price_gbp)


class ProductImageOut(BaseModel):
    url: str
    width: int = Field(ge=MIN_PRODUCT_IMAGE_DIMENSION, le=MAX_PRODUCT_IMAGE_DIMENSION)
    height: int = Field(ge=MIN_PRODUCT_IMAGE_DIMENSION, le=MAX_PRODUCT_IMAGE_DIMENSION)


class ProductOut(BaseModel):
    id: str
    title: str
    category: str
    seller_id: str
    description: str | None
    attributes: dict[str, Any]
    sku: str | None = Field(description="SKU du produit ou identifiant de l’offre GBP affichée.")
    price: PriceOut | None
    status: ProductStatus
    in_stock: bool | None
    availability: Availability | None
    images: list[ProductImageOut]

    @classmethod
    def of(cls, view: ProductView, now: datetime) -> ProductOut:
        product, offer = view.product, view.offer
        price = None if offer is None else PriceOut.of(effective_price(offer, now), offer.currency)
        return cls(id=product.id, title=product.title, category=product.category, seller_id=product.seller_id,
                   description=product.description, attributes=dict(product.attributes), sku=view.sku,
                   price=price, status=product.status,
                   in_stock=view.stock.in_stock, availability=view.stock.availability,
                   images=[ProductImageOut(url=product_image_url(image.key), width=image.width, height=image.height)
                           for image in product.images])


class PromotionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    percent: int = Field(strict=True, ge=MIN_PROMOTION_PERCENT, le=MAX_PROMOTION_PERCENT,
                         description="Remise en pourcentage du prix catalogue.")
    starts_at: datetime = Field(description="Début inclus, avec fuseau horaire.")
    ends_at: datetime = Field(description="Fin exclue, avec fuseau horaire, postérieure au début.")


class PromotionOut(BaseModel):
    percent: int
    starts_at: datetime
    ends_at: datetime
    active: bool = Field(description="Vrai si la promotion s'applique à l'instant de la réponse.")

    @classmethod
    def of(cls, promotion: Promotion, now: datetime) -> PromotionOut:
        return cls(percent=promotion.percent, starts_at=promotion.starts_at, ends_at=promotion.ends_at,
                   active=is_active(promotion, now))


class ProductPage(BaseModel):
    items: list[ProductOut]


class ErrorOut(BaseModel):
    """Refus métier : `{"detail": "<message>"}`."""

    detail: str


class ProductStateOut(BaseModel):
    id: str
    status: ProductStatus


class CategoryList(BaseModel):
    items: list[str]


class AttributeSchemaOut(BaseModel):
    type: str | list[str]
    required: bool
    enum: list[JsonValue] | None = None
    minimum: int | float | None = None
    maximum: int | float | None = None
    pattern: str | None = None


class CategorySchemaOut(BaseModel):
    category: str
    attributes: dict[str, AttributeSchemaOut]


def get_repository(request: Request) -> CatalogRepository:
    repo: CatalogRepository = request.app.state.catalog
    return repo


def get_promotion_repository(request: Request) -> PromotionRepository:
    repo: PromotionRepository = request.app.state.catalog
    return repo


def get_category_schemas(request: Request) -> Mapping[str, Mapping[str, Any]]:
    schemas: Mapping[str, Mapping[str, Any]] = request.app.state.category_schemas
    return schemas


def get_categories(request: Request) -> frozenset[str]:
    return frozenset(get_category_schemas(request))


def get_inventory(request: Request) -> CatalogInventory:
    inventory: CatalogInventory = request.app.state.inventory
    return inventory


def get_low_stock_threshold(request: Request) -> int:
    threshold: int = request.app.state.low_stock_threshold
    return threshold


def require_writer(request: Request) -> None:
    require_catalog_writer(request.headers.get("X-User-Role"), request.headers.get("X-User-Id"))


class CatalogRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()
        if self.body_field is None or not any(dep.dependency is require_writer for dep in self.dependencies):
            return handle

        async def handle_write(request: Request) -> Response:
            # FastAPI décode le JSON avant de résoudre les dépendances de route.
            require_writer(request)
            return await handle(request)

        return handle_write


Repository = Annotated[CatalogRepository, Depends(get_repository)]
Promotions = Annotated[PromotionRepository, Depends(get_promotion_repository)]
Inventory = Annotated[CatalogInventory, Depends(get_inventory)]
LowStockThreshold = Annotated[int, Depends(get_low_stock_threshold)]
CategorySchemas = Annotated[Mapping[str, Mapping[str, Any]], Depends(get_category_schemas)]
UserRole = Annotated[str | None, Header()]
UserId = Annotated[str | None, Header()]


def require_internal_reader(x_user_role: UserRole = None, x_user_id: UserId = None) -> None:
    if not x_user_role or not x_user_id:
        raise HTTPException(status_code=401, detail="identité absente")
    if not has_role(x_user_role, INTERNAL_READERS):
        raise HTTPException(status_code=403, detail="rôle insuffisant")


# Déclare `securitySchemes` et `security` dans l'OpenAPI ; ne refuse jamais lui-même (`auto_error=False`) :
# le jeton est vérifié par le gateway, les rôles par les gardes ci-dessus.
bearer = HTTPBearer(auto_error=False, description=(
    "Jeton JWT RS256. Il est vérifié par le gateway (auth_request vers le service auth) ; le service ne lit que "
    "X-User-Id et X-User-Role posés par le gateway et applique lui-même ses règles de rôle."
))

router = APIRouter(prefix="/v1/catalog", tags=["catalogue"], route_class=CatalogRoute)

VALIDATION_ERROR_CONTENT = {"application/json": {"schema": {"anyOf": [
    {"$ref": "#/components/schemas/ErrorOut"},
    {"$ref": "#/components/schemas/HTTPValidationError"},
]}}}


@router.get("/categories")
async def list_categories(schemas: CategorySchemas) -> CategoryList:
    return CategoryList(items=sorted(schemas))


@router.get("/categories/{name}/schema", response_model_exclude_none=True, responses={
    404: {"model": ErrorOut, "description": "Catégorie inconnue."},
})
async def describe_category(name: str, schemas: CategorySchemas) -> CategorySchemaOut:
    schema = schemas.get(name)
    if schema is None:
        raise HTTPException(status_code=404, detail="catégorie inconnue")
    attributes_schema = schema["properties"]["attributes"]
    required = set(attributes_schema.get("required", []))
    attributes = {
        key: AttributeSchemaOut(
            type=rules["bsonType"], required=key in required, enum=rules.get("enum"),
            minimum=rules.get("minimum"), maximum=rules.get("maximum"), pattern=rules.get("pattern"),
        )
        for key, rules in attributes_schema.get("properties", {}).items()
    }
    return CategorySchemaOut(category=name, attributes=attributes)


@router.get("/products", responses={
    403: {"model": ErrorOut, "description": "Rôle insuffisant pour inclure les produits inactifs."},
    422: {"description": "Paramètres invalides ou trop de termes de recherche.", "content": VALIDATION_ERROR_CONTENT},
})
async def get_products(
    repo: Repository,
    inventory: Inventory,
    low_stock_threshold: LowStockThreshold,
    category: Annotated[str | None, Query(pattern=CATEGORY_PATTERN)] = None,
    first: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    include_archived: Annotated[bool, Query(description="Inclut les produits inactifs (accès restreint).")] = False,
    q: Annotated[str | None, Query(
        max_length=MAX_SEARCH_LENGTH,
        description=f"Recherche dans le titre et la description, au plus {MAX_SEARCH_TERMS} termes.",
    )] = None,
    promoted: Annotated[bool, Query(description=(
        "Si vrai : seulement les produits actifs dont l'offre a une promotion en cours à cet instant, "
        "triés par `discount_percent` décroissant puis par identifiant ; incompatible avec `q`."))] = False,
    x_user_role: Annotated[str | None, Header()] = None,
    x_user_id: Annotated[str | None, Header()] = None,
) -> ProductPage:
    now = datetime.now(UTC)
    products = await list_products(repo, category=category, first=first, max_page_size=MAX_PAGE_SIZE,
                                   include_archived=include_archived, role=x_user_role, user_id=x_user_id, q=q,
                                   promoted=promoted, now=now)
    views = await product_views(repo, inventory, products, low_stock_threshold=low_stock_threshold)
    return ProductPage(items=[ProductOut.of(view, now) for view in views])


@router.get("/products/{id}", responses={
    404: {"model": ErrorOut, "description": "Produit inconnu ou inaccessible."},
})
async def get_product_detail(
    id: str,
    repo: Repository,
    inventory: Inventory,
    low_stock_threshold: LowStockThreshold,
    x_user_role: Annotated[str | None, Header()] = None,
    x_user_id: Annotated[str | None, Header()] = None,
) -> ProductOut:
    product = await get_product(repo, id, role=x_user_role, user_id=x_user_id)
    view, = await product_views(repo, inventory, [product], low_stock_threshold=low_stock_threshold)
    return ProductOut.of(view, datetime.now(UTC))


CREATION_REFUSALS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorOut, "description": "Identité absente."},
    403: {"model": ErrorOut, "description": "Rôle insuffisant ou aucun vendeur pour `X-User-Id`."},
    503: {"model": ErrorOut, "description": "Impossible de publier le produit avec son stock."},
    422: {
        "description": "Corps invalide (validation de la requête), catégorie sans schéma ou produit refusé par le "
                       "schéma de sa catégorie (erreur métier, `detail` textuel).",
        "content": VALIDATION_ERROR_CONTENT,
    },
}


@router.get(
    "/prices", dependencies=[Depends(require_internal_reader), Depends(bearer)],
    description="Lecture interne des offres GBP, y compris celles des produits archivés.",
    responses={
        401: CREATION_REFUSALS[401],
        403: {"model": ErrorOut, "description": "Rôle de lecture interne requis."},
        422: {**CREATION_REFUSALS[422], "description": "Liste de SKU invalide ou trop longue."},
    },
)
async def get_prices(
    repo: Repository,
    skus: Annotated[str, Query(
        max_length=MAX_SKUS_QUERY_LENGTH,
        description=(f"De 1 à {MAX_PRICE_BATCH_SIZE} SKU ou identifiants d’offre GBP séparés par des virgules, "
                     f"{MAX_SKU_LENGTH} caractères par valeur."),
    )],
) -> PriceBatchOut:
    prices = await prices_by_sku(repo, skus)
    now = datetime.now(UTC)
    items = []
    for sku, title, offer in prices:
        price = PriceOut.of(effective_price(offer, now), "GBP")
        items.append(PriceItemOut(sku=sku, title=title, amount=price.amount, currency="GBP",
                                  list_amount=price.list_amount, discount_percent=price.discount_percent,
                                  promotion_ends_at=price.promotion_ends_at))
    return PriceBatchOut(items=items)


@router.post("/products", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_writer), Depends(bearer)],
             responses=CREATION_REFUSALS)
async def post_product(
    body: ProductIn,
    repo: Repository,
    inventory: Inventory,
    low_stock_threshold: LowStockThreshold,
    categories: Annotated[frozenset[str], Depends(get_categories)],
    x_user_role: Annotated[str | None, Header()] = None,
    x_user_id: Annotated[str | None, Header()] = None,
) -> ProductOut:
    now = datetime.now(UTC)
    view = await create_product(repo, inventory, body.to_draft(), role=x_user_role, user_id=x_user_id,
                                categories=categories, now=now, low_stock_threshold=low_stock_threshold)
    return ProductOut.of(view, now)


WRITE_REFUSALS: dict[int | str, dict[str, Any]] = {
    401: CREATION_REFUSALS[401],
    403: {"model": ErrorOut, "description": "Rôle insuffisant."},
    404: {"model": ErrorOut, "description": "Produit inconnu."},
}


@router.patch("/products/{id}", dependencies=[Depends(require_writer), Depends(bearer)],
              responses={**WRITE_REFUSALS, 422: CREATION_REFUSALS[422]})
async def patch_product(
    id: str,
    body: ProductPatchIn,
    repo: Repository,
    inventory: Inventory,
    low_stock_threshold: LowStockThreshold,
    categories: Annotated[frozenset[str], Depends(get_categories)],
    x_user_role: Annotated[str | None, Header()] = None,
    x_user_id: Annotated[str | None, Header()] = None,
) -> ProductOut:
    now = datetime.now(UTC)
    view = await update_product(repo, inventory, id, body.to_patch(), role=x_user_role, user_id=x_user_id,
                                categories=categories, now=now, low_stock_threshold=low_stock_threshold)
    return ProductOut.of(view, now)


@router.post("/products/{id}/archive", dependencies=[Depends(require_writer), Depends(bearer)], responses={
    **WRITE_REFUSALS,
    409: {"model": ErrorOut, "description": "Suppression en cours."},
})
async def archive_product(
    id: str, repo: Repository, inventory: Inventory, x_user_role: UserRole = None, x_user_id: UserId = None,
) -> ProductStateOut:
    product = await change_product_status(repo, inventory, id, "inactive", role=x_user_role, user_id=x_user_id)
    return ProductStateOut(id=product.id, status=product.status)


@router.post("/products/{id}/restore", dependencies=[Depends(require_writer), Depends(bearer)], responses={
    **WRITE_REFUSALS,
    409: {"model": ErrorOut, "description": "Suppression en cours ou produit avec SKU sans ligne de stock."},
    503: {"model": ErrorOut, "description": "Inventaire indisponible."},
})
async def restore_product(
    id: str, repo: Repository, inventory: Inventory, x_user_role: UserRole = None, x_user_id: UserId = None,
) -> ProductStateOut:
    product = await change_product_status(repo, inventory, id, "active", role=x_user_role, user_id=x_user_id)
    return ProductStateOut(id=product.id, status=product.status)


@router.delete("/products/{id}", status_code=204, dependencies=[Depends(require_writer), Depends(bearer)], responses={
    **WRITE_REFUSALS,
    409: {"model": ErrorOut, "description": "SKU déjà réservé. Archivez le produit."},
    503: {"model": ErrorOut, "description": "Suppression du stock indisponible."},
})
async def remove_product(
    id: str, repo: Repository, inventory: Inventory, x_user_role: UserRole = None, x_user_id: UserId = None,
) -> None:
    await delete_product(repo, inventory, id, role=x_user_role, user_id=x_user_id)


@router.put("/products/{id}/promotion", dependencies=[Depends(require_writer), Depends(bearer)], responses={
    **WRITE_REFUSALS,
    404: {"model": ErrorOut, "description": "Produit inconnu ou en cours de suppression."},
    409: {"model": ErrorOut, "description": "Produit sans offre GBP."},
    422: {**CREATION_REFUSALS[422], "description": "Pourcentage hors de 1 à 90 ou dates invalides."},
}, description="Pose ou remplace la remise de l'offre GBP. Une seule remise par offre, sans cumul.")
async def put_promotion(
    id: str, body: PromotionIn, repo: Promotions, x_user_role: UserRole = None, x_user_id: UserId = None,
) -> PromotionOut:
    offer = await set_promotion(repo, id, body.percent, body.starts_at, body.ends_at,
                                role=x_user_role, user_id=x_user_id)
    return PromotionOut.of(cast(Promotion, offer.promotion), datetime.now(UTC))  # posée par `set_promotion`


@router.delete("/products/{id}/promotion", status_code=204, dependencies=[Depends(require_writer), Depends(bearer)],
               responses=WRITE_REFUSALS, description="Retire la remise ; sans effet (204) s'il n'y en avait pas.")
async def remove_promotion(
    id: str, repo: Promotions, x_user_role: UserRole = None, x_user_id: UserId = None,
) -> None:
    await clear_promotion(repo, id, role=x_user_role, user_id=x_user_id)
