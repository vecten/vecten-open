"""Every branch on the warehouse kind ends in `assert_never`, so a kind no case handles fails
there instead of taking another kind's path."""

from types import SimpleNamespace
from typing import cast

import pytest

from vecten import dbt_env, mcp_onboarding, secrets, stack
from vecten.cli.commands import dbt
from vecten.deploy import admin, bundle, tfvars
from vecten.deploy.scaleway.bootstrap import Layout
from vecten.knowhow import load_costs
from vecten.next import existing_warehouse, semantic
from vecten.scaffold.render import DEPLOY_LAYER_PATHS
from vecten.stack.compose import generate_compose
from vecten_shared.config import VectenConfig, WarehouseKind
from vecten_shared.output import ExitCode, Failure

UNHANDLED = cast(WarehouseKind, "duckdb")


def unhandled():
    return pytest.raises(AssertionError, match="Expected code to be unreachable")


def config(deploy=None) -> VectenConfig:
    namespace = SimpleNamespace(
        warehouse=SimpleNamespace(kind=UNHANDLED, existing=False, admin_user=None),
        components=["platform", "mcp"],
        environments={},
        deploy=deploy,
        has=lambda component: component == "mcp",
    )
    return cast(VectenConfig, namespace)


def test_provisioner_secret_names():
    with unhandled():
        secrets.provisioner_secret_names(config())


def test_environment_dbt_env(tmp_path):
    with unhandled(), dbt_env.environment_dbt_env(tmp_path, config(), "prod", []):
        pass


def test_local_components():
    with unhandled():
        stack.local_components(config())


def test_laptop_dbt_env(tmp_path):
    with unhandled():
        dbt._dbt_env(tmp_path, config())


def test_add_admin(tmp_path, monkeypatch):
    monkeypatch.setattr(admin, "load_config", lambda root: config())
    with unhandled():
        admin.add_admin(tmp_path, "ann", "prod")


def test_cost_estimate():
    with unhandled():
        load_costs().estimate("aws", "small", ["platform"], "standard", UNHANDLED)


def test_setup_script(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_onboarding, "script_config", lambda root: config())
    monkeypatch.setattr(mcp_onboarding, "mcp_url", lambda *args: "https://mcp.example")
    with unhandled():
        mcp_onboarding.setup_script(tmp_path, "local")


def test_catalog_rows(tmp_path):
    with unhandled():
        mcp_onboarding.catalog_rows(tmp_path, config(), ["core"], "admin")


def test_catalog_query(tmp_path):
    # The catalog read reports any error it meets as a failed read, the assertion included.
    with pytest.raises(Failure) as caught:
        mcp_onboarding._catalog_query(tmp_path, config(), "admin", "SELECT 1", None)
    assert caught.value.code == ExitCode.TOOL_FAILED
    assert "AssertionError" in caught.value.message


def test_mcp_only_items(tmp_path):
    with unhandled():
        semantic._mcp_only_items(tmp_path, config())


def test_existing_warehouse_items(tmp_path, monkeypatch):
    monkeypatch.setattr(existing_warehouse, "provisioner_secret_names", lambda config: [])
    with unhandled():
        existing_warehouse.existing_warehouse_items(tmp_path, config(), "prod")


def test_script_runs(tmp_path):
    with unhandled():
        existing_warehouse.script_runs(tmp_path, config(), "prod")


def test_access_rerun_item(tmp_path):
    with unhandled():
        existing_warehouse.access_rerun_item(tmp_path, config(), "prod")


def test_postgres_authorities(tmp_path):
    outputs = cast(bundle.EnvironmentOutputs, SimpleNamespace(postgres={}))
    with unhandled():
        bundle._write_postgres_authorities(
            tmp_path, tmp_path / "ca", config(deploy=SimpleNamespace(cloud="aws")), outputs, None
        )


def test_snowflake_root():
    with unhandled():
        tfvars.has_snowflake_root(config())


def test_tfvars_check(tmp_path):
    path = tfvars.env_tfvars_path(tmp_path, "prod")
    path.parent.mkdir(parents=True)
    path.write_text('environment = "prod"\n', encoding="utf-8")
    with unhandled():
        tfvars.check_tfvars(tmp_path, config(), "prod")


def test_compose_account_environment(tmp_path):
    with unhandled():
        generate_compose(config(), "local", [], tmp_path)


def test_scaleway_generated_secrets():
    layout = Layout(components=("platform", "mcp"), profile="standard", warehouse=UNHANDLED)
    with unhandled():
        layout.generated_names()


def test_deploy_layer_paths():
    with unhandled():
        DEPLOY_LAYER_PATHS("aws", UNHANDLED, ["platform"])
