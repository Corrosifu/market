"""Rôles transmis par l'authentification et droits partagés par les services."""
from enum import StrEnum


class Role(StrEnum):
    CLIENT = "client"
    SELLER = "seller"
    OPS = "ops"
    ADMIN = "admin"
    CATALOG_MANAGER = "catalog_manager"
    ANALYST = "analyst"
    LOGISTICS = "logistics"
    CUSTOMER = "customer"
    SERVICE_ACCOUNT = "service_account"


CUSTOMERS = frozenset({Role.CUSTOMER, Role.CLIENT})
CATALOG_WRITERS = frozenset({Role.CATALOG_MANAGER, Role.SELLER, Role.ADMIN})
LOGISTICS_WRITERS = frozenset({Role.LOGISTICS, Role.OPS, Role.ADMIN})
INTERNAL_READERS = frozenset({Role.ADMIN, Role.ANALYST, Role.LOGISTICS, Role.OPS, Role.SERVICE_ACCOUNT})
OVERVIEW_READERS = INTERNAL_READERS | {Role.CATALOG_MANAGER, Role.SELLER}
STOCK_WRITERS = LOGISTICS_WRITERS | {Role.SERVICE_ACCOUNT}
ORDER_CREATORS = CUSTOMERS | {Role.ADMIN, Role.SERVICE_ACCOUNT}
ADMINS = frozenset({Role.ADMIN})
SERVICE_ACCOUNTS = frozenset({Role.SERVICE_ACCOUNT})


def has_role(role: str | None, group: frozenset[str | None]) -> bool:
    """Teste le rôle exact. None représente un appel anonyme."""
    return role in group


# Les lignes de lecture sont séparées lorsque la portée des données diffère.
RIGHTS: dict[str, frozenset[str | None]] = {
    "catalog.read": frozenset(Role) | {None},
    "catalog.write": CATALOG_WRITERS,
    "orders.create": ORDER_CREATORS,
    "orders.read_all": INTERNAL_READERS,
    "orders.read_own": CUSTOMERS,
    "stock.read_list": INTERNAL_READERS,
    "stock.read_sku": INTERNAL_READERS,
    "stock.write": STOCK_WRITERS,
    "logistics.read": INTERNAL_READERS,
    "shipments.read_own": CUSTOMERS,
    "logistics.write": LOGISTICS_WRITERS,
    "dashboard.overview": OVERVIEW_READERS,
    "dashboard.details": INTERNAL_READERS,
    "users.read": ADMINS,
    "rights.read": ADMINS,
}
