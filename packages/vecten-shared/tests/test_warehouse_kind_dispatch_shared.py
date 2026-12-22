"""Every branch on the warehouse kind ends in `assert_never`, so a kind no case handles fails
there instead of taking another kind's path."""

from types import SimpleNamespace
from typing import cast

import pytest
from pydantic import ValidationError

from vecten_shared.config import VectenConfig, WarehouseKind, WarehouseSection
from vecten_shared.identity_setup import introspection_document, provisioner_script
from vecten_shared.osi import validate
from vecten_shared.osi.compiler import Compiler
from vecten_shared.osi.expressions import selected_expression
from vecten_shared.osi.generate import dataset_database
from vecten_shared.osi.sql_policy import read_statement
from vecten_shared.provider.runtime import OutputsRuntimeProvider

# A SQLGlot dialect that is no warehouse kind, so SQL still parses up to the dispatch.
UNHANDLED = cast(WarehouseKind, "duckdb")


def unhandled():
    return pytest.raises(AssertionError, match="Expected code to be unreachable")


def config(**warehouse):
    return SimpleNamespace(
        warehouse=SimpleNamespace(kind=UNHANDLED, **warehouse),
        project=SimpleNamespace(name="acme"),
    )


def test_runtime_warehouse_connection(tmp_path, monkeypatch):
    provider = OutputsRuntimeProvider(tmp_path, "prod")
    monkeypatch.setattr(provider, "config", lambda: config(existing=False))
    with unhandled():
        provider.connection("prod", "warehouse")


def test_dataset_database():
    with unhandled():
        dataset_database(config(database=None))


def test_bound_value_placeholder():
    compiler = Compiler(SimpleNamespace(kind=UNHANDLED), set(), 10)
    with unhandled():
        compiler.parameter(1)


def test_expression_dialects():
    with unhandled():
        validate._dialects(UNHANDLED)


def test_selected_expression():
    element = {"name": "amount", "expression": {"dialects": []}}
    with unhandled():
        selected_expression(element, UNHANDLED)


def test_show_statement():
    with unhandled():
        read_statement("SHOW search_path", kind=UNHANDLED)


def test_shared_account_validator():
    # A constructed section skips field validation, and pydantic reports the validator's
    # assertion as a validation error.
    section = WarehouseSection.model_construct(kind=UNHANDLED, shared_account=True)
    project = {"users": 1, "project": {"name": "acme", "scaffold_version": "0.1.0"}}
    with pytest.raises(ValidationError, match="Expected code to be unreachable"):
        VectenConfig.model_validate({**project, "warehouse": section})


def test_provisioner_script():
    with unhandled():
        provisioner_script(UNHANDLED, issuer="https://mcp.example")


def test_introspection_document():
    with unhandled():
        introspection_document([], UNHANDLED)
