from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from vecten_mcp.failures import NoWarehouseAccess
from vecten_mcp.warehouse.pool import PrincipalPools
from vecten_mcp.warehouse.postgres import PostgresAdapter
from vecten_mcp.warehouse.snowflake import SnowflakeAdapter
from vecten_shared.config import VectenConfig
from vecten_shared.provider import snowflake_names


def names(account="a", database="D", warehouse="W"):
    """The fixed layout's names, over a test account's database and warehouse."""
    config = VectenConfig.model_validate(
        {
            "users": 1,
            "project": {"name": "acme", "scaffold_version": "0.1.1"},
            "warehouse": {"kind": "snowflake", "account": account},
        }
    )
    return replace(
        snowflake_names(config, "prod"), account=account, database=database, warehouse=warehouse
    )


class Connection:
    def __init__(self, owner):
        self.owner, self.closed = owner, False

    def close(self):
        self.closed = True


def test_postgres_source_check_uses_catalogs_without_requiring_table_read_grants():
    from unittest.mock import MagicMock

    from sqlglot import parse_one

    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = (True,)
    adapter = PostgresAdapter(lambda: conn, lambda: None)
    assert adapter.source_exists(
        parse_one("SELECT * FROM warehouse.raw_app.orders").find(__import__("sqlglot").exp.Table)
    )
    statement, parameters = conn.execute.call_args.args
    assert "pg_catalog.pg_class" in statement
    assert parameters == ("warehouse", "raw_app", "orders")
    conn.close.assert_called_once()


def test_snowflake_source_check_calls_bounded_metadata_helper():
    from unittest.mock import MagicMock

    from sqlglot import exp, parse_one

    conn = MagicMock()
    cursor = conn.cursor.return_value
    cursor.execute.return_value.fetchone.return_value = (True,)
    adapter = SnowflakeAdapter(lambda: conn, None, None, names=names())
    assert adapter.source_exists(parse_one('SELECT * FROM raw_app."Orders"').find(exp.Table))
    assert cursor.execute.call_args.args == (
        'CALL "D"."VECTEN_ACCESS".SOURCE_EXISTS(%s,%s)',
        ("RAW_APP", "Orders"),
    )
    assert not adapter.source_exists(
        parse_one("SELECT * FROM other.raw_app.orders").find(exp.Table)
    )


class Adapter:
    def __init__(self):
        self.opened, self.granted, self.revoked = [], [], []

    def open_membership(self, name):
        self.granted.append(name)

    def close_membership(self, name):
        self.revoked.append(name)

    def connect_principal(self, principal, roles, expires_at):
        c = Connection(principal["id"])
        self.opened.append(c)
        return c


@pytest.fixture
def principal():
    return dict(id="p", warehouse_name="jane", enabled=True, provisioned=True)


def test_two_sessions_do_not_revoke_each_others_membership(principal):
    adapter = Adapter()
    pools = PrincipalPools(adapter, clock=lambda: 10)
    with pools.acquire(principal, "s1", 100) as one:
        with pools.acquire(principal, "s2", 100) as two:
            assert one is not two
    pools.revoke_session("s1")
    assert not adapter.revoked
    pools.revoke_session("s2")
    assert adapter.granted == ["jane"] and adapter.revoked == ["jane"]
    assert all(c.closed for c in adapter.opened)


def test_concurrent_principals_never_share_connection(principal):
    pools = PrincipalPools(Adapter(), clock=lambda: 10)

    def run(i):
        p = dict(principal, id=str(i), warehouse_name=f"p{i}")
        with pools.acquire(p, f"s{i}", 100) as conn:
            return conn.owner

    with ThreadPoolExecutor(max_workers=4) as executor:
        assert list(executor.map(run, range(4))) == ["0", "1", "2", "3"]
    pools.close()


def test_idle_expiry_disable_and_unprovisioned_refusal(principal):
    now = [10]
    adapter = Adapter()
    pools = PrincipalPools(adapter, clock=lambda: now[0], idle_timeout=5)
    with pools.acquire(principal, "s", 100):
        pass
    now[0] = 16
    pools.expire()
    assert adapter.revoked == ["jane"]
    with pools.acquire(principal, "new", 100):
        pools.disable_principal("p")
    assert adapter.opened[-1].closed
    for p in (dict(principal, enabled=False), dict(principal, provisioned=False)):
        with pytest.raises(NoWarehouseAccess):
            with pools.acquire(p, "bad", 100):
                pass
    with pytest.raises(ValueError, match="expired"):
        with pools.acquire(principal, "old", 15):
            pass


def test_pool_bound_refuses_excess_concurrent_connections(principal):
    pools = PrincipalPools(Adapter(), max_connections=1, clock=lambda: 1)
    with pools.acquire(principal, "s", 100):
        with pytest.raises(ValueError, match="busy"):
            with pools.acquire(principal, "s", 100):
                pass


@pytest.mark.parametrize("operation", ["disable", "revoke", "expire"])
def test_failed_membership_revocation_is_retried_by_maintenance(principal, operation):
    class UnavailableOnce(Adapter):
        def close_membership(self, name):
            if not self.revoked:
                self.revoked.append("failed")
                raise ConnectionError("warehouse unavailable")
            super().close_membership(name)

    now = [1]
    adapter = UnavailableOnce()
    pools = PrincipalPools(adapter, clock=lambda: now[0])
    with pools.acquire(principal, "s", 10) as connection:
        pass
    with pytest.raises(ConnectionError):
        if operation == "disable":
            pools.disable_principal(principal["id"])
        elif operation == "revoke":
            pools.revoke_session("s")
        else:
            now[0] = 11
            pools.expire()
    assert connection.closed
    pools.expire()
    assert adapter.revoked == ["failed", "jane"]
    assert not pools.pools


class Cursor:
    description = None

    def __init__(self, rows=()):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class SQLConnection:
    def __init__(self, rows=()):
        self.statements = []
        self.rows = rows
        self.closed = False

    def execute(self, sql, params=None):
        from psycopg.sql import Composable

        self.statements.append((sql.as_string() if isinstance(sql, Composable) else sql, params))
        return Cursor(self.rows)

    def close(self):
        self.closed = True


def test_postgres_creation_and_session_sql_never_sets_person_password(principal):
    control, query = SQLConnection(), SQLConnection()
    adapter = PostgresAdapter(lambda: control, lambda: query)
    adapter.create_account("jane", "human")
    adapter.open_membership("jane")
    adapter.connect_principal(principal, {"analyst"}, 100)
    adapter.close_membership("jane")
    text = "\n".join(s for s, _ in control.statements)
    assert 'CREATE ROLE "jane" NOLOGIN' in text
    assert "PASSWORD" not in text
    assert "WITH SET TRUE, INHERIT FALSE" in text
    assert 'REVOKE "jane" FROM "impersonator"' in text
    assert query.statements[0][0] == 'SET ROLE "jane"'
    assert query.statements[1][1] == ("jane",)


@pytest.mark.parametrize("name", ["admin_jane", "loader", 'x";DROP ROLE postgres;--'])
def test_adapter_refuses_reserved_or_malformed_account(name):
    adapter = PostgresAdapter(lambda: SQLConnection(), lambda: SQLConnection())
    with pytest.raises(ValueError):
        adapter.create_account(name, "human")


def test_snowflake_person_service_and_oauth_connection(principal):
    statements, calls = [], []

    class SFConnection:
        def cursor(self):
            return self

        def execute(self, sql, params=None):
            statements.append((sql, params))
            return self

        def fetchall(self):
            return []

        def close(self):
            pass

    def connect(**kw):
        calls.append(kw)
        return SFConnection()

    minted = []
    adapter = SnowflakeAdapter(
        lambda: SFConnection(),
        connect,
        lambda **kw: minted.append(kw) or "temporary",
        names=names("org-account", "WAREHOUSE", "COMPUTE"),
    )
    adapter.create_account("jane", "human")
    adapter.create_account("svc_reporting", "service")
    adapter.connect_principal(principal, {"analyst"}, 100)
    assert "TYPE = PERSON" in statements[0][0]
    assert "TYPE = SERVICE" in statements[1][0]
    assert not any("PASSWORD" in sql or "RSA_PUBLIC_KEY" in sql for sql, _ in statements)
    assert calls[0]["authenticator"] == "oauth" and calls[0]["user"] == "JANE"
    assert minted[0] == {"subject": "JANE", "roles": {"ANALYST"}, "expires_at": 100}
    assert calls[0]["role"] == "ANALYST"


def test_delayed_acquire_rechecks_revoked_session_under_pool_lock(principal):
    from threading import Event

    sessions = {"s"}
    paused, resume = Event(), Event()

    def validate(snapshot, sid, roles):
        if sid not in sessions:
            raise ValueError("session revoked")
        return snapshot, roles

    pools = PrincipalPools(Adapter(), clock=lambda: 1, validate=validate)

    def delayed():
        paused.set()
        resume.wait(5)
        with pools.acquire(principal, "s", 100):
            return "opened"

    with ThreadPoolExecutor(max_workers=1) as executor:
        result = executor.submit(delayed)
        assert paused.wait(5)
        sessions.remove("s")
        pools.revoke_session("s")
        resume.set()
        with pytest.raises(ValueError, match="revoked"):
            result.result()
    assert not pools.adapter.granted


def test_snowflake_owned_user_allowed_only_for_principal_registry_entry():
    class Connection:
        description = [("privilege",), ("granted_on",), ("name",), ("grant_option",)]

        def cursor(self):
            return self

        def execute(self, query):
            self.query = query
            return self

        def fetchall(self):
            if "FUTURE" in self.query:
                return []
            return [("OWNERSHIP", "USER", "JANE", "true")]

        def close(self):
            pass

    adapter = SnowflakeAdapter(Connection, None, None, names=names())
    adapter.check_scope({"jane": {"kind": "human"}})
    with pytest.raises(ValueError):
        adapter.check_scope({"jane": {"kind": "group"}})


def test_snowflake_role_ownership_requires_group_registry_kind():
    class Connection:
        description = [("privilege",), ("granted_on",), ("name",), ("grant_option",)]

        def cursor(self):
            return self

        def execute(self, query):
            self.query = query
            return self

        def fetchall(self):
            if "FUTURE" in self.query:
                return []
            return [("OWNERSHIP", "ROLE", "JANE", "true")]

        def close(self):
            pass

    adapter = SnowflakeAdapter(Connection, None, None, names=names())
    with pytest.raises(ValueError):
        adapter.check_scope({"jane": {"kind": "human"}})
    adapter.check_scope({"jane": {"kind": "group"}})


def test_postgres_schema_grants_fail_closed_until_owner_authority_is_configured():
    from contextlib import nullcontext

    class TransactionalConnection(SQLConnection):
        def transaction(self):
            return nullcontext()

    connection = TransactionalConnection(rows=[(None,)])
    adapter = PostgresAdapter(lambda: connection, lambda: connection)
    with pytest.raises(ValueError, match="install schema access helpers"):
        adapter.schema_grant("analyst", "core")
    assert all(statement.startswith("SELECT") for statement, _ in connection.statements)


class CatalogConnection(SQLConnection):
    """Answers the Postgres adapter's grant path: the helpers table exists, `schemas` and
    `relations` are what the catalogs hold, and every schema has one helper."""

    def __init__(self, schemas=(), relations=()):
        super().__init__()
        self.schemas, self.relations = set(schemas), set(relations)

    def transaction(self):
        from contextlib import nullcontext

        return nullcontext()

    def execute(self, sql, params=None):
        super().execute(sql, params)
        text = self.statements[-1][0]
        if "to_regclass" in text:
            return Cursor([("vecten_access.helpers",)])
        if "FROM pg_namespace WHERE nspname" in text:
            assert params is not None
            return Cursor([(1,)] if params[0] in self.schemas else [])
        if "FROM vecten_access.helpers" in text:
            assert params is not None
            return Cursor([("grant_" + params[0], 10)])
        if "CROSS JOIN pg_roles" in text:
            return Cursor([(10,)])
        if "FROM pg_class c JOIN pg_namespace" in text:
            assert params is not None
            return Cursor([(1,)] if tuple(params) in self.relations else [])
        return Cursor([])


def test_missing_area_helper_names_the_provisioner_recovery():
    class MissingHelper(CatalogConnection):
        def execute(self, sql, params=None):
            if "FROM vecten_access.helpers" in str(sql):
                return Cursor([])
            return super().execute(sql, params)

    connection = MissingHelper(schemas={"staging_finance"})
    adapter = PostgresAdapter(lambda: connection, lambda: connection)
    with pytest.raises(
        ValueError, match=r"staging_finance.*provisioner-script --env <env>.*--confirm-run"
    ):
        adapter.schema_grant("analyst", "staging_finance")


@pytest.mark.parametrize("grant", [True, False])
def test_postgres_grant_on_a_schema_that_does_not_exist_names_it_and_calls_no_helper(grant):
    from vecten_mcp.warehouse.base import Absent

    connection = CatalogConnection(schemas={"marts_finance"})
    adapter = PostgresAdapter(lambda: connection, lambda: connection)
    with pytest.raises(Absent, match="core_finance"):
        adapter.schema_grant("finance", "core_finance", grant)
    with pytest.raises(Absent, match="core_finance"):
        adapter.dataset_grant("finance", "core_finance.invoice", grant)
    assert not [s for s, _ in connection.statements if "vecten_access" in s and "helpers" not in s]
    adapter.schema_grant("finance", "marts_finance", grant)
    assert any('"vecten_access"."grant_marts_finance"' in s for s, _ in connection.statements)


def test_postgres_revoke_on_a_relation_that_does_not_exist_is_absent_and_its_grant_refused():
    from vecten_mcp.warehouse.base import Absent

    connection = CatalogConnection(schemas={"marts"})
    adapter = PostgresAdapter(lambda: connection, lambda: connection)
    with pytest.raises(Absent, match="marts.orders"):
        adapter.dataset_grant("finance", "marts.orders", False)
    with pytest.raises(ValueError, match="dataset relation does not exist: marts.orders") as raised:
        adapter.dataset_grant("finance", "marts.orders", True)
    assert not isinstance(raised.value, Absent)


@pytest.mark.parametrize("grant", [True, False])
def test_snowflake_grant_the_procedure_answers_absent_raises_absent(grant):
    from vecten_mcp.warehouse.base import Absent

    class Connection:
        def cursor(self):
            return self

        def execute(self, sql, params=None):
            return self

        def fetchone(self):
            return ("absent",)

        def close(self):
            pass

    adapter = SnowflakeAdapter(Connection, None, None, names=names())
    with pytest.raises(Absent, match="core_finance"):
        adapter.schema_grant("finance", "core_finance", grant)
    with pytest.raises(Absent, match="core_finance.invoice"):
        adapter.dataset_grant("finance", "D.core_finance.invoice", grant)


@pytest.mark.parametrize("grant", [True, False])
def test_snowflake_grants_call_bounded_owner_procedure(grant):
    statements = []

    class Connection:
        def cursor(self):
            return self

        def execute(self, sql, params=None):
            statements.append((sql, params))
            return self

        def fetchone(self):
            return ("ok",)

        def close(self):
            pass

    adapter = SnowflakeAdapter(Connection, None, None, names=names())
    adapter.schema_grant("finance", "staging", grant)
    adapter.dataset_grant("finance", "D.CORE.orders", grant)
    assert statements == [
        ('CALL "D"."VECTEN_ACCESS".READ_GRANT(%s,%s,%s,%s)', ("FINANCE", "STAGING", None, grant)),
        ('CALL "D"."VECTEN_ACCESS".READ_GRANT(%s,%s,%s,%s)', ("FINANCE", "CORE", "ORDERS", grant)),
    ]
    with pytest.raises(ValueError):
        adapter.dataset_grant("finance", "other.CORE.orders")
    assert len(statements) == 2


@pytest.mark.parametrize("reject", [False, True])
def test_snowflake_secondary_roles_are_explicit_and_fail_closed(principal, reject):
    class Connection:
        closed = False
        statements = []

        def cursor(self):
            return self

        def execute(self, statement):
            self.statements.append(statement)
            if reject:
                raise RuntimeError("secondary roles rejected")

        def close(self):
            self.closed = True

    connection = Connection()
    adapter = SnowflakeAdapter(
        None,
        lambda **kwargs: connection,
        lambda **kwargs: "token",
        names=names(),
    )
    if reject:
        with pytest.raises(RuntimeError, match="secondary"):
            adapter.connect_principal(principal, {"analyst", "finance"}, 100)
        assert connection.closed
    else:
        assert adapter.connect_principal(principal, {"analyst", "finance"}, 100) is connection
    assert connection.statements == ['USE SECONDARY ROLES "ANALYST", "FINANCE"']


def test_snowflake_single_role_session_runs_no_secondary_roles_statement(principal):
    statements = []

    class Connection:
        def cursor(self):
            return self

        def execute(self, statement):
            statements.append(statement)

        def close(self):
            pass

    logins = []
    adapter = SnowflakeAdapter(
        None,
        lambda **kwargs: logins.append(kwargs) or Connection(),
        lambda **kwargs: "token",
        names=names(),
    )
    adapter.connect_principal(principal, {"analyst"}, 100)
    assert logins[0]["role"] == "ANALYST" and statements == []


@pytest.mark.parametrize(
    "schema,privilege,grantable,valid",
    [
        ("CORE", "SELECT", "true", True),
        ("MARTS", "SELECT", "true", True),
        ("PRIVATE", "SELECT", "true", False),
        ("CORE", "INSERT", "true", False),
        ("CORE", "SELECT", "false", False),
    ],
)
def test_snowflake_future_grants_are_checked(schema, privilege, grantable, valid):
    class Connection:
        description = [("privilege",), ("grant_on",), ("name",), ("grant_option",)]
        query = ""

        def cursor(self):
            return self

        def execute(self, query):
            self.query = query
            return self

        def fetchall(self):
            return (
                [(privilege, "TABLE", f"D.{schema}.<TABLE>", grantable)]
                if "FUTURE" in self.query
                else []
            )

        def close(self):
            pass

    adapter = SnowflakeAdapter(Connection, None, None, names=names())
    if valid:
        adapter.check_scope({})
    else:
        with pytest.raises(ValueError, match="future"):
            adapter.check_scope({})


def test_the_session_check_tells_a_principal_without_access_from_a_revoked_session():
    from vecten_mcp.identity import Identity
    from vecten_mcp.runtime_setup import session_validator
    from vecten_mcp.state import StateStore

    state = StateStore("sqlite://")
    person = state.create_principal(
        Identity("password", "jane@example.com", "jane@example.com", "Jane"), "jane"
    )
    state.put("sessions", "s1", {"principal_id": person["id"]}, expires_at=100)
    validate = session_validator(state, clock=lambda: 10)
    with pytest.raises(NoWarehouseAccess):
        validate(person, "s1", set())
    with pytest.raises(ValueError, match="revoked") as revoked:
        validate(person, "gone", set())
    assert not isinstance(revoked.value, NoWarehouseAccess)


def _shared_names():
    config = VectenConfig.model_validate(
        {
            "users": 1,
            "project": {"name": "acme", "scaffold_version": "0.1.1"},
            "warehouse": {"kind": "snowflake", "account": "a"},
        }
    )
    return snowflake_names(config, "dev", shared_account=True)


class GrantsConnection:
    """The provisioner's connection, answering SHOW GRANTS with `grants` and no future grant."""

    description = [("privilege",), ("granted_on",), ("name",), ("grant_option",)]
    grants: list = []
    seen: list = []

    def cursor(self):
        return self

    def execute(self, query, parameters=None):
        GrantsConnection.seen.append((query, parameters))
        self.query = query
        return self

    def fetchall(self):
        return [] if "FUTURE" in self.query else self.grants

    def fetchone(self):
        return (True,)

    def close(self):
        pass


def test_the_scope_check_reads_and_compares_with_the_snowflake_names(monkeypatch):
    monkeypatch.setattr(GrantsConnection, "seen", [])
    monkeypatch.setattr(
        GrantsConnection,
        "grants",
        [
            ("USAGE", "ROLE", "ANALYST_ACME_DEV", "false"),
            ("USAGE", "DATABASE", "ACME_DEV", "false"),
            ("USAGE", "WAREHOUSE", "ACME_DEV_WH", "false"),
            ("USAGE", "SCHEMA", "ACME_DEV.VECTEN_ACCESS", "false"),
            ("USAGE", "PROCEDURE", "ACME_DEV.VECTEN_ACCESS.CHECK_BINDING(VARCHAR)", "false"),
            (
                "USAGE",
                "PROCEDURE",
                "ACME_DEV.VECTEN_ACCESS.SOURCE_EXISTS(VARCHAR, VARCHAR)",
                "false",
            ),
        ],
    )
    monkeypatch.setattr(HoldersConnection, "holders", {})
    adapter = SnowflakeAdapter(HoldersConnection, None, None, names=_shared_names())
    adapter.check_scope({})
    assert [query for query, _ in GrantsConnection.seen] == [
        'SHOW GRANTS TO ROLE "PROVISIONER_ACME_DEV"',
        'SHOW FUTURE GRANTS TO ROLE "PROVISIONER_ACME_DEV"',
        "SHOW DATABASES LIKE 'ACME_DEV'",
        'SHOW GRANTS OF ROLE "PROVISIONER_ACME_DEV"',
        'SHOW GRANTS OF ROLE "ANALYST_ACME_DEV"',
    ]
    # The fixed layout's analyst role belongs to another project in a shared account.
    monkeypatch.setattr(GrantsConnection, "grants", [("USAGE", "ROLE", "ANALYST", "false")])
    with pytest.raises(ValueError, match="ANALYST"):
        adapter.check_scope({})


def test_the_access_procedures_live_in_the_names_access_schema(monkeypatch):
    from sqlglot import exp, parse_one

    monkeypatch.setattr(GrantsConnection, "seen", [])
    names = replace(_shared_names(), access_schema="ACCESS_HELPERS")
    adapter = SnowflakeAdapter(GrantsConnection, None, None, names=names)
    adapter.schema_grant("analyst", "core")
    adapter.source_exists(parse_one("SELECT * FROM core.orders").find(exp.Table))
    assert [query for query, _ in GrantsConnection.seen] == [
        'CALL "ACME_DEV"."ACCESS_HELPERS".READ_GRANT(%s,%s,%s,%s)',
        'CALL "ACME_DEV"."ACCESS_HELPERS".SOURCE_EXISTS(%s,%s)',
    ]


def test_the_default_groups_role_is_the_names_analyst_role(monkeypatch):
    monkeypatch.setattr(GrantsConnection, "seen", [])
    minted = []
    adapter = SnowflakeAdapter(
        GrantsConnection,
        lambda **kwargs: Connection("query"),
        lambda **kwargs: minted.append(kwargs) or "token",
        names=_shared_names(),
    )
    adapter.membership("analyst", "jane")
    adapter.schema_grant("analyst", "core")
    adapter.connect_principal({"warehouse_name": "jane"}, {"analyst"}, 1)
    assert GrantsConnection.seen == [
        ('GRANT ROLE "ANALYST_ACME_DEV" TO USER "JANE_ACME_DEV"', None),
        (
            'CALL "ACME_DEV"."VECTEN_ACCESS".READ_GRANT(%s,%s,%s,%s)',
            ("ANALYST_ACME_DEV", "CORE", None, True),
        ),
    ]
    assert minted[0]["roles"] == {"ANALYST_ACME_DEV"}


class UsersConnection(GrantsConnection):
    """The provisioner's connection, answering SHOW USERS with `users`."""

    users: list = []

    @property
    def description(self):
        if self.query == "SHOW USERS":
            return [("name",), ("last_success_login",)]
        return GrantsConnection.description

    def fetchall(self):
        if self.query == "SHOW USERS":
            return self.users
        return super().fetchall()


def _shared_adapter(monkeypatch, minted=None, logins=None):
    monkeypatch.setattr(GrantsConnection, "seen", [])
    monkeypatch.setattr(GrantsConnection, "grants", [])
    monkeypatch.setattr(UsersConnection, "users", [])
    # Holders the Snowflake root and the script grant, before the MCP created anyone.
    holders = {
        role: [h for h in found if h[0] == "ROLE" or h[1].startswith("PROVISIONER")]
        for role, found in LEGITIMATE_HOLDERS.items()
    }
    monkeypatch.setattr(HoldersConnection, "holders", holders)

    def connect(**kwargs):
        if logins is not None:
            logins.append(kwargs)
        return Connection("query")

    def mint(**kwargs):
        if minted is not None:
            minted.append(kwargs)
        return "token"

    return SnowflakeAdapter(HoldersConnection, connect, mint, names=_shared_names())


POLICY = '"ACME_DEV"."VECTEN_ACCESS"."MCP_SIGN_IN"'


def test_a_shared_account_suffixes_every_user_and_role_the_adapter_names(monkeypatch):
    minted, logins = [], []
    adapter = _shared_adapter(monkeypatch, minted, logins)
    adapter.create_account("jane", "human")
    adapter.create_account("svc_reporting", "service")
    adapter.create_group("finance")
    adapter.membership("finance", "jane")
    adapter.membership("finance", "jane", grant=False)
    adapter.schema_grant("finance", "marts")
    adapter.drop_group("finance")
    adapter.drop_account("jane")
    assert [query for query, _ in GrantsConnection.seen] == [
        'CREATE USER "JANE_ACME_DEV" TYPE = PERSON',
        f'ALTER USER "JANE_ACME_DEV" SET AUTHENTICATION POLICY {POLICY}',
        'CREATE USER "SVC_REPORTING_ACME_DEV" TYPE = SERVICE',
        f'ALTER USER "SVC_REPORTING_ACME_DEV" SET AUTHENTICATION POLICY {POLICY}',
        'CREATE ROLE "FINANCE_ACME_DEV"',
        'GRANT ROLE "FINANCE_ACME_DEV" TO USER "JANE_ACME_DEV"',
        'REVOKE ROLE "FINANCE_ACME_DEV" FROM USER "JANE_ACME_DEV"',
        'CALL "ACME_DEV"."VECTEN_ACCESS".READ_GRANT(%s,%s,%s,%s)',
        'DROP ROLE "FINANCE_ACME_DEV"',
        'DROP USER "JANE_ACME_DEV"',
    ]
    assert GrantsConnection.seen[7][1] == ("FINANCE_ACME_DEV", "MARTS", None, True)
    adapter.connect_principal({"warehouse_name": "jane"}, {"finance"}, 1)
    assert minted == [{"subject": "JANE_ACME_DEV", "roles": {"FINANCE_ACME_DEV"}, "expires_at": 1}]
    assert (logins[0]["user"], logins[0]["role"]) == ("JANE_ACME_DEV", "FINANCE_ACME_DEV")


def test_a_fixed_account_sets_no_authentication_policy(monkeypatch):
    monkeypatch.setattr(GrantsConnection, "seen", [])
    adapter = SnowflakeAdapter(GrantsConnection, None, None, names=names())
    adapter.create_account("jane", "human")
    assert [query for query, _ in GrantsConnection.seen] == ['CREATE USER "JANE" TYPE = PERSON']


def test_a_shared_account_adopts_no_existing_user(monkeypatch):
    adapter = _shared_adapter(monkeypatch)
    assert adapter.inspect_account("jane") is None
    monkeypatch.setattr(UsersConnection, "users", [("JANE", None)])
    assert adapter.inspect_account("jane") is None
    monkeypatch.setattr(UsersConnection, "users", [("JANE_ACME_DEV", "2026-11-01")])
    with pytest.raises(ValueError, match="JANE_ACME_DEV") as refused:
        adapter.inspect_account("jane")
    assert "adopt" in str(refused.value)
    assert not any(q.startswith(("ALTER", "CREATE", "GRANT")) for q, _ in GrantsConnection.seen)


def test_a_fixed_account_still_offers_adoption(monkeypatch):
    monkeypatch.setattr(UsersConnection, "users", [("JANE", "2026-11-01")])
    adapter = SnowflakeAdapter(UsersConnection, None, None, names=names())
    account = adapter.inspect_account("jane")
    assert account.can_adopt and account.name == "jane"


@pytest.mark.parametrize(
    ("grant", "valid"),
    [
        (("OWNERSHIP", "USER", "JANE_ACME_DEV", "true"), True),
        (("OWNERSHIP", "USER", "JANE", "true"), False),
        (("OWNERSHIP", "USER", "JANE_ACME_PROD", "true"), False),
        (("OWNERSHIP", "ROLE", "FINANCE_ACME_DEV", "true"), True),
        (("OWNERSHIP", "ROLE", "FINANCE_ACME_PROD", "true"), False),
        (("OWNERSHIP", "ROLE", "FINANCE", "true"), False),
        (("APPLY", "AUTHENTICATION_POLICY", "ACME_DEV.VECTEN_ACCESS.MCP_SIGN_IN", "false"), True),
        (("APPLY", "AUTHENTICATION_POLICY", "ACME_PROD.VECTEN_ACCESS.MCP_SIGN_IN", "false"), False),
        (("APPLY", "AUTHENTICATION_POLICY", "ACME_DEV.VECTEN_ACCESS.OTHER", "false"), False),
        # The service users' key-pair-only policy is the administrator's to set, never the MCP's.
        (
            ("APPLY", "AUTHENTICATION_POLICY", "ACME_DEV.VECTEN_ACCESS.SERVICE_SIGN_IN", "false"),
            False,
        ),
        (
            ("APPLY", "AUTHENTICATION_POLICY", "ACME_DEV.VECTEN_SIGN_IN.SERVICE_SIGN_IN", "false"),
            False,
        ),
        (("USAGE", "DATABASE", "ACME_PROD", "false"), False),
    ],
)
def test_the_shared_scope_check_reads_the_registry_without_the_suffix(monkeypatch, grant, valid):
    adapter = _shared_adapter(monkeypatch)
    monkeypatch.setattr(GrantsConnection, "grants", [grant])
    registry = {"jane": {"kind": "human"}, "finance": {"kind": "group"}}
    if valid:
        adapter.check_scope(registry)
    else:
        with pytest.raises(ValueError, match=grant[2]):
            adapter.check_scope(registry)


def test_the_fixed_scope_check_refuses_any_policy_grant(monkeypatch):
    monkeypatch.setattr(
        GrantsConnection,
        "grants",
        [("APPLY", "AUTHENTICATION_POLICY", "D.VECTEN_ACCESS.MCP_SIGN_IN", "false")],
    )
    with pytest.raises(ValueError, match="APPLY"):
        SnowflakeAdapter(GrantsConnection, None, None, names=names()).check_scope({})


class PolicyRefused(UsersConnection):
    def execute(self, query, parameters=None):
        if "AUTHENTICATION POLICY" in query:
            GrantsConnection.seen.append((query, parameters))
            raise RuntimeError("policy refused")
        return super().execute(query, parameters)


def test_a_user_whose_policy_cannot_be_set_is_dropped_again(monkeypatch):
    monkeypatch.setattr(GrantsConnection, "seen", [])
    adapter = SnowflakeAdapter(PolicyRefused, None, None, names=_shared_names())
    with pytest.raises(RuntimeError, match="policy refused"):
        adapter.create_account("jane", "human")
    assert [query for query, _ in GrantsConnection.seen] == [
        'CREATE USER "JANE_ACME_DEV" TYPE = PERSON',
        f'ALTER USER "JANE_ACME_DEV" SET AUTHENTICATION POLICY {POLICY}',
        'DROP USER "JANE_ACME_DEV"',
    ]


class HoldersConnection(UsersConnection):
    """The provisioner's connection in a shared account: SHOW GRANTS TO ROLE answers
    `grants`, SHOW DATABASES the deploy role as the owner, SHOW GRANTS OF ROLE `holders`."""

    holders: dict = {}

    @property
    def description(self):
        if self.query.startswith("SHOW DATABASES"):
            return [("name",), ("owner",)]
        if self.query.startswith("SHOW GRANTS OF ROLE"):
            return [("role",), ("granted_to",), ("grantee_name",)]
        return UsersConnection.description.fget(self)

    def fetchall(self):
        if self.query.startswith("SHOW DATABASES"):
            return [("ACME_DEV", "DEPLOY_ROLE")]
        if self.query.startswith("SHOW GRANTS OF ROLE"):
            role = self.query.split('"')[1]
            return [(role, kind, name) for kind, name in self.holders.get(role, [])]
        return super().fetchall()


LEGITIMATE_HOLDERS = {
    "PROVISIONER_ACME_DEV": [
        ("USER", "PROVISIONER_ACME_DEV"),
        ("ROLE", "SYSADMIN"),
        ("ROLE", "DEPLOY_ROLE"),
    ],
    "ANALYST_ACME_DEV": [
        ("ROLE", "PROVISIONER_ACME_DEV"),
        ("ROLE", "SYSADMIN"),
        ("ROLE", "DEPLOY_ROLE"),
        ("USER", "JANE_ACME_DEV"),
    ],
}


@pytest.mark.parametrize(
    ("role", "holder", "refused"),
    [
        (None, None, False),
        ("PROVISIONER_ACME_DEV", ("USER", "MALLORY"), True),
        ("PROVISIONER_ACME_DEV", ("ROLE", "PROVISIONER_ACME_PROD"), True),
        ("ANALYST_ACME_DEV", ("USER", "JANE_ACME_PROD"), True),
        ("ANALYST_ACME_DEV", ("ROLE", "FINANCE_ACME_DEV"), False),
    ],
)
def test_the_shared_scope_check_refuses_a_stranger_holding_an_environment_role(
    monkeypatch, role, holder, refused
):
    monkeypatch.setattr(GrantsConnection, "seen", [])
    monkeypatch.setattr(
        GrantsConnection,
        "grants",
        [
            ("OWNERSHIP", "USER", "JANE_ACME_DEV", "true"),
            ("OWNERSHIP", "ROLE", "FINANCE_ACME_DEV", "true"),
        ],
    )
    holders = {name: list(found) for name, found in LEGITIMATE_HOLDERS.items()}
    if role:
        holders[role].append(holder)
    monkeypatch.setattr(HoldersConnection, "holders", holders)
    adapter = SnowflakeAdapter(HoldersConnection, None, None, names=_shared_names())
    registry = {"jane": {"kind": "human"}, "finance": {"kind": "group"}}
    if refused:
        with pytest.raises(ValueError, match=f"{role}.*{holder[1]}"):
            adapter.check_scope(registry)
    else:
        adapter.check_scope(registry)
    queries = [query for query, _ in GrantsConnection.seen]
    assert 'SHOW GRANTS OF ROLE "PROVISIONER_ACME_DEV"' in queries
    if not refused:
        assert 'SHOW GRANTS OF ROLE "ANALYST_ACME_DEV"' in queries


def test_the_fixed_scope_check_reads_no_holders(monkeypatch):
    monkeypatch.setattr(GrantsConnection, "seen", [])
    monkeypatch.setattr(GrantsConnection, "grants", [])
    SnowflakeAdapter(HoldersConnection, None, None, names=names()).check_scope({})
    assert not any("GRANTS OF" in query for query, _ in GrantsConnection.seen)


class PolicyAndDropRefused(PolicyRefused):
    def execute(self, query, parameters=None):
        if query.startswith("DROP USER"):
            GrantsConnection.seen.append((query, parameters))
            raise RuntimeError("drop refused")
        return super().execute(query, parameters)


def test_a_user_left_without_its_policy_is_named_for_an_administrator(monkeypatch):
    monkeypatch.setattr(GrantsConnection, "seen", [])
    adapter = SnowflakeAdapter(PolicyAndDropRefused, None, None, names=_shared_names())
    with pytest.raises(RuntimeError) as caught:
        adapter.create_account("jane", "human")
    message = str(caught.value)
    assert "JANE_ACME_DEV" in message and "DROP USER" in message
    assert "policy refused" in message
