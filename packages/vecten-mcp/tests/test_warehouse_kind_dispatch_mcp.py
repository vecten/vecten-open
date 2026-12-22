"""Every branch on the warehouse kind ends in `assert_never`, so a kind no case handles fails
there instead of taking another kind's path."""

from contextlib import contextmanager
from functools import partial
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest

from vecten_mcp import app_sql, runtime_setup
from vecten_mcp.audit import audit_statements, receipt
from vecten_mcp.queries import QueryService
from vecten_shared.config import WarehouseKind
from vecten_shared.output import Failure

# A SQLGlot dialect that is no warehouse kind, so SQL still parses up to the dispatch.
UNHANDLED = cast(WarehouseKind, "duckdb")


def unhandled():
    return pytest.raises(AssertionError, match="Expected code to be unreachable")


def config(kind=UNHANDLED):
    return SimpleNamespace(
        warehouse=SimpleNamespace(kind=kind),
        mcp=SimpleNamespace(admins=[]),
        deploy=None,
        has=lambda component: True,
    )


def test_statement_execution():
    @contextmanager
    def acquire(principal, session, expires, roles):
        yield MagicMock()

    state = SimpleNamespace(get=lambda *args: None, group=lambda group: {"warehouse_role": "r"})
    query = QueryService(state, SimpleNamespace(acquire=acquire), kind=UNHANDLED)
    caller = SimpleNamespace(
        principal={"id": "p", "warehouse_name": "jane"},
        session_id="s",
        expires_at=1000,
        groups={"finance"},
    )
    with unhandled():
        query.execute(caller, "SELECT amount FROM marts.orders", [], receipt("abc"))


def test_audited_show_statement():
    with unhandled():
        audit_statements("SHOW search_path", kind=UNHANDLED)


def test_app_functions():
    with unhandled():
        app_sql._warehouse_functions(UNHANDLED)


def test_model_database():
    with unhandled():
        runtime_setup.model_database(config(), adapter=None)


def test_build_watch():
    with unhandled():
        runtime_setup.build_watch(config())


def configure(tmp_path, monkeypatch, kind=UNHANDLED):
    monkeypatch.delenv("VECTEN_ENV", raising=False)
    monkeypatch.delenv("VECTEN_PROVIDER", raising=False)
    monkeypatch.delenv("VECTEN_MCP_PUBLIC_URL", raising=False)
    for name in ("LocalMcpSecrets", "StateStore", "SigningKeys", "PasswordBackend"):
        monkeypatch.setattr(runtime_setup, name, MagicMock())
    monkeypatch.setattr(runtime_setup, "get_provider", MagicMock())
    monkeypatch.setattr(runtime_setup, "state_url", MagicMock())
    monkeypatch.setattr(runtime_setup, "admin_link_reader", MagicMock())
    monkeypatch.setattr(runtime_setup, "backend_name", lambda mcp, env: "password")
    runtime_setup.configured_runtime(tmp_path, config(kind), SimpleNamespace())


def test_warehouse_adapter(tmp_path, monkeypatch):
    with unhandled():
        configure(tmp_path, monkeypatch)


def test_every_mcp_branch_answers_for_bigquery(tmp_path, monkeypatch):
    refused = partial(pytest.raises, Failure, match="not available on BigQuery")
    assert runtime_setup.build_watch(config("bigquery")) is None
    assert app_sql.FUNCTIONS["bigquery"] == frozenset()
    with pytest.raises(ValueError, match="not available on BigQuery"):
        audit_statements("SHOW TABLES", kind="bigquery")
    with refused():
        runtime_setup.model_database(config("bigquery"), adapter=None)
    with refused():
        configure(tmp_path, monkeypatch, "bigquery")
