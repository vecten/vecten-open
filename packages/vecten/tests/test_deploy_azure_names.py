import re
import uuid

import pytest

from vecten.deploy.names import (
    AZURE_ACCOUNT_ROLES,
    azure_account_name,
    azure_role_assignment_name,
    azure_vault_prefix,
    azure_writer_role_id,
)

SUB = "00000000-0000-0000-0000-000000000001"


@pytest.mark.parametrize("role", AZURE_ACCOUNT_ROLES)
def test_account_names_fit_azure_and_are_stable(role):
    name = azure_account_name(SUB, "acme", "prod", role)
    assert re.fullmatch(r"[a-z0-9]{24}", name)
    assert name == azure_account_name(SUB, "acme", "prod", role)
    assert name.startswith("vt" + role[0])


def test_account_names_differ_by_role_environment_and_subscription():
    names = {azure_account_name(SUB, "acme", "prod", r) for r in AZURE_ACCOUNT_ROLES}
    assert len(names) == len(AZURE_ACCOUNT_ROLES)
    assert azure_account_name(SUB, "acme", "prod", "env") != azure_account_name(
        SUB, "acme", "staging", "env"
    )
    other = "00000000-0000-0000-0000-000000000002"
    assert azure_account_name(SUB, "acme", "prod", "env") != azure_account_name(
        other, "acme", "prod", "env"
    )


def test_an_unknown_account_role_is_refused():
    with pytest.raises(ValueError):
        azure_account_name(SUB, "acme", "prod", "logs")


def test_vault_prefix_leaves_room_for_every_scope():
    prefix = azure_vault_prefix(SUB, "acme", "prod")
    assert re.fullmatch(r"kv[0-9a-f]{12}", prefix)
    # Key Vault names are at most 24 characters; platform is the longest scope.
    assert len(f"{prefix}-platform") <= 24


def test_writer_role_id_is_a_guid_fixed_per_subscription():
    first = azure_writer_role_id(SUB)
    assert str(uuid.UUID(first)) == first
    assert first == azure_writer_role_id(SUB)
    assert first != azure_writer_role_id("00000000-0000-0000-0000-000000000002")


def test_role_assignment_name_is_fixed_per_scope_role_and_principal():
    a = azure_role_assignment_name("/s/1", "role-a", "p-1")
    assert str(uuid.UUID(a)) == a
    assert a == azure_role_assignment_name("/s/1", "role-a", "p-1")
    assert a != azure_role_assignment_name("/s/1", "role-a", "p-2")
    assert a != azure_role_assignment_name("/s/2", "role-a", "p-1")
