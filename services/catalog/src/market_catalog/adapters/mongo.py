"""Accès MongoDB du catalogue (client asynchrone natif de pymongo).

Chaque filtre est construit ici, à partir de valeurs typées (`str`, `int`) : aucune structure venue d'un client
n'est transmise telle quelle à MongoDB, donc aucun opérateur (`$ne`, `$where`...) ne peut être injecté.
"""
from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime
from typing import Any
from weakref import WeakValueDictionary

from bson.errors import InvalidDocument
from market_catalog.adapters.schemas import (
    OFFER_SCHEMA,
    SELLER_SCHEMA,
    CategorySchemas,
    load_category_schemas,
    products_validator,
)
from market_catalog.domain.model import (
    InvalidRequest,
    Offer,
    Product,
    ProductConflict,
    ProductCreationFailed,
    ProductFields,
    ProductImage,
    ProductRejected,
    ProductStatus,
    Seller,
    UnknownProduct,
)
from market_catalog.domain.promotion import Promotion
from market_catalog.settings import (
    DEFAULT_DATABASE,
    MONGO_SEARCH_MAX_TIME_MS,
    MONGO_SERVER_SELECTION_TIMEOUT_MS,
    SCHEMAS_DIR,
)
from pymongo import ASCENDING, DESCENDING, TEXT, AsyncMongoClient, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError, OperationFailure, WriteError
from pymongo.monitoring import CommandListener

Document = dict[str, Any]

PRODUCTS, OFFERS, SELLERS = "products", "offers", "sellers"
DOCUMENT_VALIDATION_FAILURE = 121  # code d'erreur MongoDB d'un document refusé par le validateur

logger = logging.getLogger(__name__)


def _validation_document(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _validation_list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _product_validation_paths(error: OperationFailure) -> tuple[str, ...]:
    """Ne reprend que les noms des champs publics de la branche de la catégorie du produit."""
    err_info = _validation_document(_validation_document(error.details).get("errInfo"))
    details = _validation_document(err_info.get("details"))
    if details.get("operatorName") == "$or":
        branches = [
            _validation_document(entry).get("details")
            for entry in _validation_list(details.get("clausesNotSatisfied"))
        ]
    else:
        branches = [details]
    for candidate in branches:
        branch = _validation_document(candidate)
        if branch.get("operatorName") == "$and":
            clauses = _validation_list(branch.get("clausesNotSatisfied"))
            # Les autres branches contiennent aussi le refus du prédicat sur la catégorie.
            if len(clauses) != 1:
                continue
            branch = _validation_document(_validation_document(clauses[0]).get("details"))
        if branch.get("operatorName") != "$jsonSchema":
            continue
        paths = []
        for rule in _validation_list(branch.get("schemaRulesNotSatisfied")):
            for entry in _validation_list(_validation_document(rule).get("propertiesNotSatisfied")):
                property_error = _validation_document(entry)
                name = property_error.get("propertyName")
                if isinstance(name, str) and name in {"title", "category", "description"}:
                    paths.append(name)
                elif name == "attributes":
                    for detail in _validation_list(property_error.get("details")):
                        attribute_rule = _validation_document(detail)
                        names = [
                            _validation_document(item).get("propertyName")
                            for item in _validation_list(attribute_rule.get("propertiesNotSatisfied"))
                        ]
                        names.extend(_validation_list(attribute_rule.get("missingProperties")))
                        names.extend(_validation_list(attribute_rule.get("additionalProperties")))
                        paths.extend(f"attributes.{attribute}" for attribute in names
                                     if isinstance(attribute, str) and attribute)
        if paths:
            return tuple(dict.fromkeys(paths))
    return ("attributes",)


async def ensure_collections(db: AsyncDatabase[Document], schemas: CategorySchemas) -> None:
    """Crée les collections et (ré)applique leurs validateurs ; idempotent, rejoué à chaque démarrage."""
    validators: dict[str, Mapping[str, Any]] = {
        PRODUCTS: products_validator(schemas),
        OFFERS: {"$jsonSchema": OFFER_SCHEMA},
        SELLERS: {"$jsonSchema": SELLER_SCHEMA},
    }
    existing = set(await db.list_collection_names())
    for name, validator in validators.items():
        options: dict[str, Any] = {"validator": validator, "validationLevel": "strict", "validationAction": "error"}
        if name in existing:
            await db.command("collMod", name, **options)
        else:
            await db.create_collection(name, **options)
    await db[PRODUCTS].create_index([("category", ASCENDING), ("_id", ASCENDING)])
    await db[PRODUCTS].create_index("sku", unique=True, sparse=True)
    await db[PRODUCTS].create_index([("title", TEXT), ("description", TEXT)], default_language="none")
    await db[OFFERS].create_index([("product_id", ASCENDING)])
    # Filtre `promoted` : seules les offres remisées sont indexées (aucune migration, index additif).
    await db[OFFERS].create_index(
        [("promotion.ends_at", ASCENDING)], partialFilterExpression={"promotion": {"$exists": True}},
    )


@asynccontextmanager
async def open_catalog(mongo_url: str, *, event_listeners: Sequence[CommandListener] = ()
                       ) -> AsyncIterator[tuple[MongoCatalog, CategorySchemas]]:
    """Connexion, collections et validateurs en place ; la base est celle de l'URL, sinon `DEFAULT_DATABASE`."""
    client: AsyncMongoClient[Document] = AsyncMongoClient(
        mongo_url, tz_aware=True, appname="market-catalog",
        serverSelectionTimeoutMS=MONGO_SERVER_SELECTION_TIMEOUT_MS, event_listeners=list(event_listeners),
    )
    try:
        db = client.get_default_database(default=DEFAULT_DATABASE)
        schemas = load_category_schemas(SCHEMAS_DIR)
        await ensure_collections(db, schemas)
        logger.info("catalogue prêt : base %s, catégories %s", db.name, ", ".join(sorted(schemas)))
        yield MongoCatalog(db), schemas
    finally:
        await client.close()


def _product_images(metadata: object) -> tuple[ProductImage, ...]:
    if not isinstance(metadata, list):
        return ()
    images = []
    for image in metadata:
        if isinstance(image, Mapping):
            try:
                images.append(ProductImage(key=image["key"], width=image["width"], height=image["height"]))
            except (KeyError, ValueError):
                continue
    return tuple(images)


def _product(doc: Mapping[str, Any]) -> Product:
    return Product(id=doc["_id"], title=doc["title"], category=doc["category"], seller_id=doc["seller_id"],
                   created_at=doc["created_at"], attributes=doc.get("attributes", {}),
                   description=doc.get("description"), sku=doc.get("sku"), status=doc.get("status", "active"),
                   deletion_previous_status=doc.get("deletion_previous_status"),
                   images=_product_images(doc.get("images")), showcase=doc.get("showcase") is True)


def _product_doc(product: Product) -> Document:
    doc: Document = {"_id": product.id, "title": product.title, "category": product.category,
                     "seller_id": product.seller_id, "attributes": dict(product.attributes),
                     "created_at": product.created_at, "status": product.status}
    if product.sku is not None:
        doc["sku"] = product.sku
    if product.description is not None:
        doc["description"] = product.description
    if product.images:
        doc["images"] = [asdict(image) for image in product.images]
    if product.showcase:
        doc["showcase"] = True
    return doc


def _promotion(doc: object) -> Promotion | None:
    if not isinstance(doc, Mapping):
        return None
    return Promotion(percent=doc["percent"], starts_at=doc["starts_at"], ends_at=doc["ends_at"])


def _promotion_doc(promotion: Promotion) -> Document:
    return {"percent": promotion.percent, "starts_at": promotion.starts_at, "ends_at": promotion.ends_at}


def _offer(doc: Mapping[str, Any]) -> Offer:
    return Offer(id=doc["_id"], product_id=doc["product_id"], seller_id=doc["seller_id"],
                 price_cents=doc["price_cents"], currency=doc["currency"], created_at=doc["created_at"],
                 promotion=_promotion(doc.get("promotion")))


def _offer_doc(offer: Offer) -> Document:
    doc: Document = {"_id": offer.id, "product_id": offer.product_id, "seller_id": offer.seller_id,
                     "price_cents": offer.price_cents, "currency": offer.currency, "created_at": offer.created_at}
    if offer.promotion is not None:
        doc["promotion"] = _promotion_doc(offer.promotion)
    return doc


def _editable_product_filter(product_id: str) -> Document:
    return {"_id": product_id, "deletion_previous_status": {"$exists": False}}


class MongoCatalog:
    """Dépôt du catalogue : produits, vendeurs, offres."""

    def __init__(self, db: AsyncDatabase[Document]) -> None:
        self._db = db
        self._product_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    def product_write_lock(self, product_id: str) -> asyncio.Lock:
        lock = self._product_locks.get(product_id)
        if lock is None:
            lock = self._product_locks[product_id] = asyncio.Lock()
        return lock

    async def ping(self) -> bool:
        reply = await self._db.command("ping")
        return bool(reply.get("ok"))

    async def list_products(
        self, *, category: str | None, first: int, include_archived: bool = False, q: str | None = None,
    ) -> list[Product]:
        query: Document = {} if include_archived else {"status": {"$ne": "inactive"}}
        if category is not None:
            query["category"] = str(category)
        if q:
            query["$text"] = {"$search": str(q)}
        # Ordre de la liste : produits en vitrine, puis produits avec au moins une image, puis `_id`. Sans produit
        # en vitrine ni image, c'est l'ordre par `_id` d'avant. Le rang est calculé à la lecture : l'ordre suit les
        # photos ajoutées ou retirées sans écriture supplémentaire (quelques milliers de produits, tri en mémoire).
        pipeline: list[Document] = [
            {"$match": query},
            {"$addFields": {"_rank": {"$cond": [
                {"$eq": ["$showcase", True]}, 0,
                {"$cond": [{"$gt": [{"$size": {"$ifNull": ["$images", []]}}, 0]}, 1, 2]},
            ]}}},
            {"$sort": {"_rank": ASCENDING, "_id": ASCENDING}},
            {"$limit": int(first)},
            {"$project": {"_rank": 0}},
        ]
        if q:
            # Recherche texte : titre contenant l'expression, puis pertinence, puis le rang ci-dessus.
            pipeline[1:] = [
                {"$addFields": {
                    "_score": {"$meta": "textScore"},
                    "_exact": {
                        "$cond": [
                            {"$regexMatch": {"input": "$title", "regex": re.escape(str(q)), "options": "i"}},
                            0,
                            1,
                        ]
                    },
                    **pipeline[1]["$addFields"],
                }},
                {"$sort": {"_exact": ASCENDING, "_score": DESCENDING, "_rank": ASCENDING, "_id": ASCENDING}},
                {"$limit": int(first)},
                {"$project": {"_rank": 0, "_score": 0, "_exact": 0}},
            ]
        kwargs: Document = {"maxTimeMS": MONGO_SEARCH_MAX_TIME_MS} if q else {}
        cursor = await self._db[PRODUCTS].aggregate(pipeline, **kwargs)
        return [_product(doc) async for doc in cursor]

    async def list_promoted_products(self, *, category: str | None, first: int, now: datetime) -> list[Product]:
        """Produits actifs dont l'offre GBP a une remise en cours à `now`, du plus fort pourcentage au plus faible,
        puis par identifiant de produit."""
        product_match: Document = {"p.status": {"$ne": "inactive"}, "p.deletion_previous_status": {"$exists": False}}
        if category is not None:
            product_match["p.category"] = str(category)
        pipeline: list[Document] = [
            {"$match": {"currency": "GBP", "promotion.starts_at": {"$lte": now}, "promotion.ends_at": {"$gt": now}}},
            {"$lookup": {"from": PRODUCTS, "localField": "product_id", "foreignField": "_id", "as": "p"}},
            {"$match": product_match},
            {"$sort": {"promotion.percent": -1, "product_id": ASCENDING}},
            {"$limit": int(first)},
        ]
        cursor = await self._db[OFFERS].aggregate(pipeline)
        return [_product(doc["p"][0]) async for doc in cursor]

    async def find_product(self, product_id: str, *, include_archived: bool) -> Product | None:
        query: Document = {"_id": str(product_id)}
        if not include_archived:
            query["status"] = {"$ne": "inactive"}
        doc = await self._db[PRODUCTS].find_one(query)
        return None if doc is None else _product(doc)

    async def products_by_skus(self, skus: Sequence[str]) -> dict[str, Product]:
        query = {"sku": {"$in": [str(sku) for sku in skus]}}
        return {doc["sku"]: _product(doc) async for doc in self._db[PRODUCTS].find(query)}

    async def products_by_ids(self, ids: Sequence[str]) -> dict[str, Product]:
        query = {"_id": {"$in": [str(i) for i in ids]}}
        return {doc["_id"]: _product(doc) async for doc in self._db[PRODUCTS].find(query)}

    async def offers_by_product_ids(self, product_ids: Sequence[str]) -> dict[str, Offer]:
        query = {"product_id": {"$in": [str(i) for i in product_ids]}, "currency": "GBP"}
        offers: dict[str, Offer] = {}
        async for doc in self._db[OFFERS].find(query).sort("_id", ASCENDING):
            offer = _offer(doc)
            offers.setdefault(offer.product_id, offer)
        return offers

    async def gbp_offers_by_ids(self, ids: Sequence[str]) -> dict[str, Offer]:
        query = {"_id": {"$in": [str(i) for i in ids]}, "currency": "GBP"}
        return {doc["_id"]: _offer(doc) async for doc in self._db[OFFERS].find(query)}

    async def has_products(self) -> bool:
        return await self._db[PRODUCTS].find_one({}, projection={"_id": 1}) is not None

    async def insert_product(self, product: Product) -> None:
        try:
            await self._db[PRODUCTS].insert_one(_product_doc(product))
        except (OverflowError, InvalidDocument) as err:
            # Filet : la validation d'entrée refuse déjà ces cas ; un document non encodable en BSON reste une
            # erreur de la requête (422), jamais une erreur du serveur (500).
            raise InvalidRequest("document non encodable") from err
        except DuplicateKeyError as err:
            raise ProductCreationFailed("création du produit indisponible") from err
        except WriteError as err:
            if err.code == DOCUMENT_VALIDATION_FAILURE:
                logger.info("produit refusé par le schéma de la catégorie %s", product.category)
                raise ProductRejected(
                    f"le produit ne respecte pas le schéma de la catégorie {product.category}",
                    paths=_product_validation_paths(err),
                ) from err
            raise

    async def set_product_status(self, product_id: str, status: ProductStatus) -> None:
        result = await self._db[PRODUCTS].update_one(
            _editable_product_filter(product_id), {"$set": {"status": status}},
        )
        if not result.matched_count:
            product = await self.find_product(product_id, include_archived=True)
            if product is None:
                raise UnknownProduct("produit inconnu")
            raise ProductConflict("suppression en cours pour ce produit")

    async def update_product_fields(self, product_id: str, fields: ProductFields) -> Product:
        values: Document = dict(fields)
        changes: Document = {"$set": values}
        if "description" in values and values["description"] is None:
            del values["description"]
            changes["$unset"] = {"description": ""}
        try:
            doc = await self._db[PRODUCTS].find_one_and_update(
                _editable_product_filter(product_id), changes, return_document=ReturnDocument.AFTER,
            )
        except (OverflowError, InvalidDocument) as err:
            raise InvalidRequest("document non encodable") from err
        except OperationFailure as err:
            if err.code == DOCUMENT_VALIDATION_FAILURE:
                raise ProductRejected(
                    "le produit ne respecte pas le schéma de sa catégorie", paths=_product_validation_paths(err),
                ) from err
            raise
        if doc is None:
            raise UnknownProduct("produit inconnu")
        return _product(doc)

    async def set_gbp_price(self, product: Product, cents: int, now: datetime) -> None:
        # Le cas d'usage partage le verrou par produit avec la suppression.
        if await self._db[PRODUCTS].find_one(_editable_product_filter(product.id), projection={"_id": 1}) is None:
            raise UnknownProduct("produit inconnu")
        await self._db[OFFERS].find_one_and_update(
            {"product_id": product.id, "currency": "GBP"},
            {"$set": {"price_cents": cents}, "$setOnInsert": {
                "_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"market:catalog:offer:{product.id}")),
                "seller_id": product.seller_id, "created_at": now,
            }},
            sort=[("_id", ASCENDING)], upsert=True,
        )

    async def set_gbp_promotion(self, product_id: str, promotion: Promotion | None) -> bool:
        """Pose ou retire la remise de l'offre GBP affichée (la première par `_id`, comme `offers_by_product_ids`).
        Faux si le produit n'a pas d'offre GBP."""
        changes: Document = {"$unset": {"promotion": ""}} if promotion is None \
            else {"$set": {"promotion": _promotion_doc(promotion)}}
        offer = await self._db[OFFERS].find_one_and_update(
            {"product_id": str(product_id), "currency": "GBP"}, changes, sort=[("_id", ASCENDING)],
            projection={"_id": 1},
        )
        return offer is not None

    async def delete_product(self, product_id: str) -> None:
        await self._db[PRODUCTS].delete_one({"_id": product_id})

    async def begin_product_deletion(self, product_id: str) -> Product:
        doc = await self._db[PRODUCTS].find_one_and_update(
            {"_id": product_id},
            [{"$set": {
                "deletion_previous_status": {"$ifNull": ["$deletion_previous_status", "$status", "active"]},
                "status": "inactive",
            }}],
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            raise UnknownProduct("produit inconnu")
        return _product(doc)

    async def cancel_product_deletion(self, product_id: str) -> None:
        await self._db[PRODUCTS].update_one(
            {"_id": product_id, "deletion_previous_status": {"$exists": True}},
            [{"$set": {"status": "$deletion_previous_status"}}, {"$unset": "deletion_previous_status"}],
        )

    async def delete_product_offers(self, product_id: str) -> None:
        await self._db[OFFERS].delete_many({"product_id": product_id})

    async def insert_offer(self, offer: Offer) -> None:
        await self._db[OFFERS].insert_one(_offer_doc(offer))

    async def delete_offer(self, offer_id: str) -> None:
        await self._db[OFFERS].delete_one({"_id": offer_id})

    async def find_seller(self, seller_id: str) -> Seller | None:
        doc = await self._db[SELLERS].find_one({"_id": str(seller_id)})
        return None if doc is None else Seller(id=doc["_id"], name=doc["name"])

    async def sellers_by_ids(self, seller_ids: Sequence[str]) -> list[Seller | None]:
        """Une seule requête pour tous les identifiants (DataLoader), résultats dans l'ordre demandé."""
        ids = [str(i) for i in seller_ids]
        found = {doc["_id"]: Seller(id=doc["_id"], name=doc["name"])
                 async for doc in self._db[SELLERS].find({"_id": {"$in": ids}})}
        return [found.get(i) for i in ids]

    async def upsert_seller(self, seller: Seller, created_at: datetime) -> None:
        await self._db[SELLERS].replace_one(
            {"_id": seller.id}, {"_id": seller.id, "name": seller.name, "created_at": created_at}, upsert=True)

    async def upsert_products(self, products: Iterable[Product]) -> None:
        for product in products:
            # Conserver les photos existantes si le nouvel objet n'en fournit pas, dans la même écriture.
            await self._db[PRODUCTS].update_one(
                {"_id": product.id},
                [{"$replaceWith": {"$mergeObjects": [{"images": "$images"}, {"$literal": _product_doc(product)}]}}],
                upsert=True,
            )

    async def upsert_offers(self, offers: Iterable[Offer]) -> None:
        for offer in offers:
            await self._db[OFFERS].replace_one({"_id": offer.id}, _offer_doc(offer), upsert=True)
