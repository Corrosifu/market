"""GraphQL du catalogue contre MongoDB : requêtes réellement comptées (pas de N+1), entrées bornées et typées."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from market_catalog.settings import GRAPHQL_MAX_ALIASES, GRAPHQL_MAX_DEPTH, GRAPHQL_MAX_TOKENS, MAX_PAGE_SIZE
from market_common.roles import Role
from pymongo import monitoring
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.database import Database
from pymongo.errors import WriteError

NOW = datetime(2026, 11, 15, tzinfo=UTC)
SELLERS = [f"seller-{i}" for i in range(3)]
PRODUCT_COUNT = 12
WRITER_HEADERS = {"X-User-Role": Role.CATALOG_MANAGER, "X-User-Id": "gestionnaire"}


class FindCounter(monitoring.CommandListener):
    """Compte les commandes `find` réellement envoyées à MongoDB, par collection."""

    def __init__(self) -> None:
        self.finds: Counter[str] = Counter()
        self.seller_filters: list[Any] = []

    def started(self, event: monitoring.CommandStartedEvent) -> None:
        if event.command_name == "aggregate":  # la liste des produits est une agrégation (tri vitrine)
            self.finds[event.command["aggregate"]] += 1
        elif event.command_name == "find":
            collection = event.command["find"]
            self.finds[collection] += 1
            if collection == "sellers":
                self.seller_filters.append(event.command["filter"])

    def succeeded(self, event: monitoring.CommandSucceededEvent) -> None:
        pass

    def failed(self, event: monitoring.CommandFailedEvent) -> None:
        pass


@pytest.fixture
def counter() -> FindCounter:
    return FindCounter()


@pytest.fixture
def gql(app_factory: Any, counter: FindCounter, mongo_db: Database[dict[str, Any]]) -> Iterator[TestClient]:
    with app_factory(event_listeners=[counter]) as client:
        mongo_db.sellers.insert_many([{"_id": s, "name": f"Vendeur {s}", "created_at": NOW} for s in SELLERS])
        mongo_db.products.insert_many([
            {"_id": f"p-{i:02d}", "title": f"Livre {i}", "category": "books", "seller_id": SELLERS[i % 3],
             "created_at": NOW, "attributes": {"author": "A", "isbn": "9782070409189"}}
            for i in range(PRODUCT_COUNT)
        ])
        counter.finds.clear()
        yield client


def run(
    client: TestClient, query: str, variables: dict[str, Any] | None = None,
    *, headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    response = client.post("/v1/catalog/graphql", json={"query": query, "variables": variables or {}}, headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_products_expose_id_title_and_category(gql: TestClient) -> None:
    body = run(gql, "{ products(first: 3) { id title category } }")

    assert "errors" not in body
    assert body["data"]["products"] == [
        {"id": f"p-{i:02d}", "title": f"Livre {i}", "category": "books"} for i in range(3)
    ]


def test_products_can_be_filtered_by_category(gql: TestClient) -> None:
    body = run(gql, 'query($c: String) { products(category: $c, first: 5) { id } }', {"c": "electronics"})

    assert body == {"data": {"products": []}}


def test_graphql_archived_list_and_detail_are_visible_to_a_writer(
    gql: TestClient, mongo_db: Database[dict[str, Any]],
) -> None:
    mongo_db.products.update_one({"_id": "p-00"}, {"$set": {"status": "inactive"}})
    archived_list = "{ products(first: 1, includeArchived: true) { id status } }"
    for headers in (None, {"X-User-Role": Role.CUSTOMER, "X-User-Id": "reader"}):
        body = run(gql, archived_list, headers=headers)
        assert body["errors"][0]["extensions"]["code"] == "FORBIDDEN"

    assert run(gql, archived_list, headers=WRITER_HEADERS) == {
        "data": {"products": [{"id": "p-00", "status": "inactive"}]},
    }
    detail = '{ product(id: "p-00") { id status } }'
    assert run(gql, detail) == {"data": {"product": None}}
    assert run(gql, detail, headers=WRITER_HEADERS) == {"data": {"product": {"id": "p-00", "status": "inactive"}}}


def test_graphql_mutations_apply_the_same_changes_seen_in_rest(
    gql: TestClient, mongo_db: Database[dict[str, Any]],
) -> None:
    sku = "SKU-000000000001"
    path = "/v1/catalog/products/p-00"
    mongo_db.products.update_one({"_id": "p-00"}, {"$set": {"sku": sku}})
    mongo_db.offers.insert_one({
        "_id": "existing", "product_id": "p-00", "seller_id": SELLERS[0], "price_cents": 1250,
        "currency": "GBP", "created_at": NOW,
    })
    gql.app.state.inventory.stock_by_sku = AsyncMock(return_value={sku: 0})
    delete_stock = gql.app.state.inventory.delete_stock = AsyncMock()

    updated = run(gql, '''
        mutation {
          updateProduct(id: "p-00", input: {title: "Nouveau titre", priceGbp: "25.00"}) {
            title price { amount currency }
          }
        }
    ''', headers=WRITER_HEADERS)
    price = {"amount": "25.00", "currency": "GBP"}
    assert updated == {"data": {"updateProduct": {"title": "Nouveau titre", "price": price}}}
    assert gql.get(path).json()["price"] == {**price, "list_amount": None, "discount_percent": None,
                                             "promotion_ends_at": None}
    assert list(mongo_db.offers.find({"product_id": "p-00"}).distinct("_id")) == ["existing"]

    for mutation, status in [("archiveProduct", "inactive"), ("restoreProduct", "active")]:
        result = run(gql, f'mutation {{ {mutation}(id: "p-00") {{ id status }} }}', headers=WRITER_HEADERS)
        assert result == {"data": {mutation: {"id": "p-00", "status": status}}}
        assert gql.get(path, headers=WRITER_HEADERS).json()["status"] == status

    assert run(gql, 'mutation { deleteProduct(id: "p-00") }', headers=WRITER_HEADERS) == {
        "data": {"deleteProduct": True},
    }
    delete_stock.assert_awaited_once_with(sku)
    assert gql.get(path, headers=WRITER_HEADERS).status_code == 404


@pytest.mark.parametrize("creating", [True, False], ids=["create", "update"])
def test_invalid_category_attributes_are_reported_without_mongo_details(
    gql: TestClient, mongo_db: Database[dict[str, Any]], creating: bool,
) -> None:
    attributes = {"pages": 0, "book_format": "valeur-confidentielle"}
    if creating:
        mongo_db.sellers.insert_one({"_id": WRITER_HEADERS["X-User-Id"], "name": "Gestionnaire", "created_at": NOW})
        mutation = "mutation ($input: ProductInput!) { createProduct(input: $input) { id } }"
        variables = {"input": {"title": "Livre invalide", "category": "books", "priceGbp": "1.00",
                               "initialStock": 0, "attributes": attributes}}
    else:
        mutation = 'mutation ($input: ProductPatchInput!) { updateProduct(id: "p-00", input: $input) { id } }'
        variables = {"input": {"attributes": attributes}}

    body = run(gql, mutation, variables, headers=WRITER_HEADERS)

    [error] = body["errors"]
    assert error["message"] == "Produit invalide."
    assert error["extensions"]["code"] == "BAD_USER_INPUT"
    assert {field["path"] for field in error["extensions"]["fields"]} == {
        "attributes.pages", "attributes.book_format",
    }
    assert {field["message"] for field in error["extensions"]["fields"]} == {
        "Le produit ne respecte pas le schéma de sa catégorie.",
    }
    assert "valeur-confidentielle" not in str(body) and "schemaRulesNotSatisfied" not in str(body)


def test_unknown_category_attributes_have_a_bounded_error_response(gql: TestClient) -> None:
    attributes = {f"unknown_{i:03d}_" + "x" * 100: 1 for i in range(60)}
    response = gql.post("/v1/catalog/graphql", headers=WRITER_HEADERS, json={
        "query": 'mutation ($input: ProductPatchInput!) { updateProduct(id: "p-00", input: $input) { id } }',
        "variables": {"input": {"attributes": attributes}},
    })

    assert response.status_code == 200
    [error] = response.json()["errors"]
    extensions = error["extensions"]
    assert extensions["code"] == "BAD_USER_INPUT"
    assert extensions["truncated"] is True
    fields = extensions["fields"]
    assert len(fields) == len({field["path"] for field in fields}) == 20
    assert all(field["path"].startswith("attributes.unknown_") and len(field["path"]) == 80 for field in fields)
    assert len(response.content) < 4_000


def test_malformed_mongo_validation_details_keep_public_errors(
    gql: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = WriteError("détail interne", 121, {
        "errInfo": {"details": {"operatorName": "$or", "clausesNotSatisfied": [
            {}, {"details": None}, {"details": []},
            {"details": {"operatorName": "$jsonSchema", "schemaRulesNotSatisfied": [
                {"propertiesNotSatisfied": [{"propertyName": []}, {"propertyName": "attributes", "details": None}]},
            ]}},
        ]}},
    })
    monkeypatch.setattr(AsyncCollection, "find_one_and_update", AsyncMock(side_effect=failure))

    rest = gql.patch("/v1/catalog/products/p-00", json={"title": "Titre"}, headers=WRITER_HEADERS)
    body = run(gql, 'mutation { updateProduct(id: "p-00", input: {title: "Titre"}) { id } }',
               headers=WRITER_HEADERS)

    assert rest.status_code == 422
    [error] = body["errors"]
    assert error["extensions"]["code"] == "BAD_USER_INPUT"
    assert [field["path"] for field in error["extensions"]["fields"]] == ["attributes"]
    assert "détail interne" not in str(body) + rest.text


@pytest.mark.parametrize("first", [1, 5, PRODUCT_COUNT])
def test_sellers_are_loaded_in_one_batch_whatever_the_number_of_products(
    gql: TestClient, counter: FindCounter, first: int
) -> None:
    body = run(gql, "query($n: Int!) { products(first: $n) { id seller { id name } } }", {"n": first})

    assert "errors" not in body
    products = body["data"]["products"]
    assert len(products) == first
    assert all(p["seller"]["name"] == f"Vendeur {p['seller']['id']}" for p in products)
    # Une requête pour les produits, une seule pour tous leurs vendeurs : jamais une par produit.
    assert counter.finds == Counter({"products": 1, "sellers": 1})
    [seller_filter] = counter.seller_filters
    assert sorted(seller_filter["_id"]["$in"]) == sorted({SELLERS[i % 3] for i in range(first)})


@pytest.mark.parametrize("first", [0, -3, MAX_PAGE_SIZE + 1])
def test_first_outside_the_bound_is_an_error_without_query(gql: TestClient, counter: FindCounter, first: int) -> None:
    body = run(gql, "query($n: Int!) { products(first: $n) { id } }", {"n": first})

    assert body["errors"] and body["data"] is None
    assert counter.finds == Counter()


@pytest.mark.parametrize("category", [{"$ne": None}, ["books"], 1])
def test_non_string_category_is_rejected_before_any_query(
    gql: TestClient, counter: FindCounter, category: Any
) -> None:
    body = run(gql, "query($c: String) { products(category: $c) { id } }", {"c": category})

    assert body["errors"] and not body.get("data")
    assert counter.finds == Counter()


def test_operator_shaped_category_string_matches_nothing_or_is_refused(gql: TestClient) -> None:
    body = run(gql, 'query($c: String) { products(category: $c) { id } }', {"c": '{"$ne": null}'})

    assert not (body.get("data") or {}).get("products")


def test_deepest_legitimate_query_stays_within_the_depth_limit(gql: TestClient) -> None:
    # Le schéma actuel ne dépasse pas 3 niveaux (products > seller > name) : la limite de profondeur protège les
    # évolutions du schéma. Les champs d'introspection (`__schema`) sont ignorés par Strawberry pour la profondeur ;
    # leur coût est borné par le nombre de jetons (test ci-dessous).
    assert GRAPHQL_MAX_DEPTH >= 3

    body = run(gql, "{ products(first: 1) { seller { name } } }")

    assert "errors" not in body


def test_deep_introspection_query_is_bounded_by_the_token_limit(gql: TestClient) -> None:
    nested = "name " + "ofType { " * 400 + "name" + " }" * 400
    body = run(gql, f"{{ __schema {{ types {{ fields {{ type {{ {nested} }} }} }} }} }}")

    assert body["errors"] and not body.get("data")


def test_query_with_too_many_aliases_is_refused(gql: TestClient, counter: FindCounter) -> None:
    aliases = " ".join(f"a{i}: products(first: 1) {{ id }}" for i in range(GRAPHQL_MAX_ALIASES + 1))

    body = run(gql, f"{{ {aliases} }}")

    assert body["errors"] and not body.get("data")
    assert counter.finds == Counter()


def test_query_with_too_many_tokens_is_refused(gql: TestClient, counter: FindCounter) -> None:
    fields = " ".join(["id"] * GRAPHQL_MAX_TOKENS)

    body = run(gql, f"{{ products(first: 1) {{ {fields} }} }}")

    assert body["errors"] and not body.get("data")
    assert counter.finds == Counter()


def test_graphql_is_not_served_over_get(gql: TestClient, counter: FindCounter) -> None:
    response = gql.get("/v1/catalog/graphql", params={"query": "{ products(first: 1) { id } }"})

    assert response.status_code == 400
    assert counter.finds == Counter()



def test_graphql_loads_selected_prices_and_stock_once_for_a_page(
    gql: TestClient, counter: FindCounter, mongo_db: Database[dict[str, Any]],
) -> None:
    skus = ["SKU-000000000001", "SKU-000000000002"]
    for i, sku in enumerate(skus):
        product_id = f"p-{i:02d}"
        mongo_db.products.update_one({"_id": product_id}, {"$set": {"sku": sku}})
        mongo_db.offers.insert_one({
            "_id": f"offer-{i}", "product_id": product_id, "seller_id": SELLERS[i], "price_cents": 1250 + i,
            "currency": "GBP", "created_at": NOW,
        })
    stock = AsyncMock(return_value={skus[0]: 2, skus[1]: 0})
    gql.app.state.inventory.stock_by_sku = stock

    body = run(gql, "{ products(first: 2) { sku price { amount currency } inStock availability } }")

    assert body == {"data": {"products": [
        {"sku": skus[0], "price": {"amount": "12.50", "currency": "GBP"}, "inStock": True, "availability": "low"},
        {"sku": skus[1], "price": {"amount": "12.51", "currency": "GBP"}, "inStock": False,
         "availability": "out_of_stock"},
    ]}}
    assert counter.finds == Counter({"products": 1, "offers": 1})
    stock.assert_awaited_once_with(skus)
