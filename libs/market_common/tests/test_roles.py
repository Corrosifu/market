import pytest
from market_common import roles


@pytest.mark.parametrize(
    ("group", "members"),
    [
        (roles.CUSTOMERS, {"customer", "client"}),
        (roles.CATALOG_WRITERS, {"catalog_manager", "seller", "admin"}),
        (roles.LOGISTICS_WRITERS, {"logistics", "ops", "admin"}),
        (roles.INTERNAL_READERS, {"admin", "analyst", "logistics", "ops", "service_account"}),
        (roles.OVERVIEW_READERS, {"admin", "analyst", "logistics", "ops", "service_account",
                                  "catalog_manager", "seller"}),
        (roles.STOCK_WRITERS, {"admin", "logistics", "ops", "service_account"}),
        (roles.ORDER_CREATORS, {"admin", "service_account", "customer", "client"}),
        (roles.ADMINS, {"admin"}),
        (roles.SERVICE_ACCOUNTS, {"service_account"}),
    ],
)
def test_role_groups_match_the_authorized_roles(group, members):
    assert group == members
    for role in roles.Role:
        assert roles.has_role(role.value, group) == (role.value in members)
    assert not roles.has_role(None, group)
    assert not roles.has_role("unknown", group)


def test_rights_preserve_public_catalog_and_scoped_customer_access():
    customer_actions = {
        "catalog.read", "orders.create", "orders.read_own", "shipments.read_own",
    }
    for customer in ("customer", "client"):
        assert {action for action, group in roles.RIGHTS.items() if roles.has_role(customer, group)} == customer_actions
    assert {action for action, group in roles.RIGHTS.items() if roles.has_role(None, group)} == {"catalog.read"}


def test_rights_reserve_writes_and_administration_for_the_intended_groups():
    assert roles.RIGHTS == {
        "catalog.read": frozenset(roles.Role) | {None},
        "catalog.write": roles.CATALOG_WRITERS,
        "orders.create": roles.ORDER_CREATORS,
        "orders.read_all": roles.INTERNAL_READERS,
        "orders.read_own": roles.CUSTOMERS,
        "stock.read_list": roles.INTERNAL_READERS,
        "stock.read_sku": roles.INTERNAL_READERS,
        "stock.write": roles.STOCK_WRITERS,
        "logistics.read": roles.INTERNAL_READERS,
        "shipments.read_own": roles.CUSTOMERS,
        "logistics.write": roles.LOGISTICS_WRITERS,
        "dashboard.overview": roles.OVERVIEW_READERS,
        "dashboard.details": roles.INTERNAL_READERS,
        "users.read": roles.ADMINS,
        "rights.read": roles.ADMINS,
    }
