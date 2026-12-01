from functools import partial

import pytest

from vecten_platform.sync import destination
from vecten_platform.sync.context import RuntimeContext
from vecten_platform.sync.destination import build_destination, warehouse_destination
from vecten_shared.config import VectenConfig, save_config
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import ConnectionSpec, snowflake_names


def test_postgres_destination_carries_the_spec_and_password():
    spec = ConnectionSpec(
        kind="postgres",
        database="warehouse",
        role="loader",
        auth="password",
        host="localhost",
        port=55432,
    )
    dest = build_destination(spec, "pw")
    assert dest.destination_type.endswith("postgres")
    creds = dest.config_params["credentials"]
    assert creds == {
        "host": "localhost",
        "port": 55432,
        "username": "loader",
        "password": "pw",
        "database": "warehouse",
    }


def test_snowflake_destination_carries_account_role_and_warehouse():
    spec = ConnectionSpec(
        kind="snowflake",
        database="DW",
        role="loader",
        auth="password",
        account="xy12345.eu-central-1",
        warehouse="LOAD_WH",
    )
    dest = build_destination(spec, "pw")
    assert dest.destination_type.endswith("snowflake")
    assert dest.config_params["credentials"] == {
        "host": "xy12345.eu-central-1",
        "username": "loader",
        "password": "pw",
        "database": "DW",
        "role": "loader",
        "warehouse": "LOAD_WH",
    }


def test_non_password_auth_is_refused():
    spec = ConnectionSpec(
        kind="postgres", database="warehouse", role="loader", auth="impersonation", host="h"
    )
    with pytest.raises(Failure) as exc:
        build_destination(spec, "pw")
    assert exc.value.code == ExitCode.PREREQUISITE


def test_unknown_warehouse_kind_is_refused():
    # The kind is outside the declared Literal on purpose: the refusal is under test.
    spec = ConnectionSpec(kind="bigquery", database="dw", role="loader", auth="password")  # ty: ignore[invalid-argument-type]
    with pytest.raises(Failure) as exc:
        build_destination(spec, "pw")
    assert exc.value.code == ExitCode.PREREQUISITE
    assert "bigquery" in exc.value.message


PEM = "-----BEGIN PRIVATE KEY-----\nMIIE\n-----END PRIVATE KEY-----\n"


def test_snowflake_key_pair_destination_carries_the_private_key_and_no_password():
    spec = ConnectionSpec(
        kind="snowflake",
        database="ACME",
        role="LOADER",
        auth="key_pair",
        account="ACME-PROD",
        warehouse="ACME_PROD_WH",
    )
    dest = build_destination(spec, PEM)
    assert dest.config_params["credentials"] == {
        "host": "ACME-PROD",
        "username": "LOADER",
        "private_key": PEM,
        "database": "ACME",
        "role": "LOADER",
        "warehouse": "ACME_PROD_WH",
    }


def test_key_pair_on_postgres_is_refused():
    spec = ConnectionSpec(kind="postgres", database="w", role="loader", auth="key_pair", host="h")
    with pytest.raises(Failure) as exc:
        build_destination(spec, PEM)
    assert exc.value.code == ExitCode.PREREQUISITE


class Provider:
    """Answers one connection and records the secret names read."""

    def __init__(self, spec: ConnectionSpec, secret: str):
        self.spec = spec
        self.secret = secret
        self.read: list[str] = []

    def connection(self, env, name):
        return self.spec

    def get_secret(self, name):
        self.read.append(name)
        return self.secret


def _ctx(tmp_path, provider, env):
    return RuntimeContext(tmp_path, tmp_path / "connectors", env, provider, tmp_path / "dlt")


def _snowflake_project(root):
    config = VectenConfig.model_validate(
        {
            "users": 1,
            "components": ["platform"],
            "project": {"name": "acme", "scaffold_version": "0.1.1"},
            "warehouse": {"kind": "snowflake", "account": "ACME-PROD"},
        }
    )
    save_config(root, config)


ANALYSTS = ConnectionSpec(
    kind="snowflake",
    database="ACME",
    role="ANALYST",
    auth="external_oauth",
    account="ACME-PROD",
    warehouse="ACME_PROD_WH",
)


def test_a_deployed_snowflake_project_loads_as_the_loader_by_key_pair(tmp_path):
    _snowflake_project(tmp_path)
    provider = Provider(ANALYSTS, PEM)
    dest = warehouse_destination(_ctx(tmp_path, provider, "prod"))
    assert provider.read == ["SNOWFLAKE_LOADER_PRIVATE_KEY"]
    creds = dest.config_params["credentials"]
    assert creds["username"] == "LOADER" and creds["role"] == "LOADER"
    assert creds["private_key"] == PEM and "password" not in creds


def test_the_loader_takes_its_user_and_role_from_the_snowflake_names(tmp_path, monkeypatch):
    _snowflake_project(tmp_path)
    shared = partial(snowflake_names, shared_account=True)
    monkeypatch.setattr(destination, "snowflake_names", shared)
    spec, _ = destination.loader_connection(_ctx(tmp_path, Provider(ANALYSTS, PEM), "dev"))
    assert spec.role == "LOADER_ACME_DEV" and spec.auth == "key_pair"


def test_a_postgres_project_loads_with_the_loader_password(tmp_path):
    spec = ConnectionSpec(
        kind="postgres",
        database="warehouse",
        role="loader",
        auth="password",
        host="postgres",
        port=5432,
    )
    provider = Provider(spec, "pw")
    dest = warehouse_destination(_ctx(tmp_path, provider, "local"))
    assert provider.read == ["LOADER_PASSWORD"]
    assert dest.config_params["credentials"]["password"] == "pw"
