import importlib.util
import sys
from pathlib import Path

import pytest

from vecten.deploy import azure as azure_pkg
from vecten.deploy.azure import bootstrap
from vecten.deploy.azure.control import AzureControlPlane
from vecten.deploy.control import SUPPORTED_CLOUDS, ControlPlane, get_control_plane
from vecten_shared.output import ExitCode, Failure


def _fake_module():
    name = "vecten_tests_azure_arm_fake"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            name, Path(__file__).with_name("azure_arm_fake.py")
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


fakes = _fake_module()
SUB = "00000000-0000-0000-0000-00000000000a"


def test_azure_has_its_control_plane_before_projects_can_choose_it(tmp_path):
    # A project names azure once the scaffold renders it, which also lists it as supported.
    assert "azure" not in SUPPORTED_CLOUDS
    plane = get_control_plane("azure", tmp_path, "prod")
    assert isinstance(plane, AzureControlPlane)
    assert isinstance(plane, ControlPlane)
    assert plane.cloud == "azure"
    assert plane.cloud_only_plans_refresh is False
    assert plane.admin_grants == ("azure_pg_admin",)
    assert plane.guarded_resources == ("azurerm_postgresql_flexible_server",)


def test_check_login_takes_the_subscription_from_the_environment(tmp_path, monkeypatch):
    fakes.FakeArm().install(monkeypatch)
    monkeypatch.setenv("AZURE_SUBSCRIPTION_ID", SUB)
    monkeypatch.setattr(
        azure_pkg.control, "az_account", lambda: pytest.fail("az must not run in CI")
    )
    assert AzureControlPlane(tmp_path, "prod").check_login() == SUB


def test_check_login_asks_az_on_the_laptop(tmp_path, monkeypatch):
    fakes.FakeArm().install(monkeypatch)
    monkeypatch.delenv("AZURE_SUBSCRIPTION_ID", raising=False)
    monkeypatch.setattr(azure_pkg.control, "az_account", lambda: {"id": SUB, "tenantId": "t"})
    assert AzureControlPlane(tmp_path, "prod").check_login() == SUB


def test_no_login_exits_3(tmp_path, monkeypatch):
    monkeypatch.delenv("AZURE_SUBSCRIPTION_ID", raising=False)

    def no_login():
        raise Failure(ExitCode.PREREQUISITE, "not signed in to Azure; run `az login`")

    monkeypatch.setattr(azure_pkg.control, "az_account", no_login)
    with pytest.raises(Failure) as exc:
        AzureControlPlane(tmp_path, "prod").check_login()
    assert exc.value.code == ExitCode.PREREQUISITE and "az login" in exc.value.message


def test_bootstrap_env_hands_bootstrap_the_target(tmp_path, monkeypatch):
    arm = fakes.FakeArm().install(monkeypatch)
    arm.credential.claims = {"oid": "operator-oid", "idtyp": "user", "tid": "tenant-x"}
    monkeypatch.setenv("AZURE_SUBSCRIPTION_ID", SUB)
    monkeypatch.setattr(
        azure_pkg.control,
        "check_tfvars",
        lambda root, config, env: {"region": "polandcentral", "dns_zone": "acme.example"},
    )
    seen = {}

    def prepare(arm_client, target):
        seen["target"] = target
        return bootstrap.Prepared(
            state_bucket="vtsstate",
            cloud_ids={"subscription": SUB},
            environment_variables={"AZURE_CLIENT_ID": "c"},
            repository_variables={"AZURE_TENANT_ID": "tenant-x"},
            report={"created": ["x"]},
        )

    monkeypatch.setattr(azure_pkg.control.bootstrap, "prepare", prepare)
    plane = AzureControlPlane(tmp_path, "prod")
    config = type("C", (), {"project": type("P", (), {"name": "acme"})()})()
    monkeypatch.setattr(plane, "config", lambda: config)
    account = plane.check_login()
    result = plane.bootstrap_env(
        "prod",
        "acme/data",
        "main",
        account,
        subject_prefixes=["repo:acme/data", "repo:acme@1/data@2"],
    )
    target = seen["target"]
    assert (target.project, target.env, target.region, target.subscription) == (
        "acme",
        "prod",
        "polandcentral",
        SUB,
    )
    assert target.tenant == "tenant-x" and target.dns_zone == "acme.example"
    assert target.subject_prefixes == ("repo:acme/data", "repo:acme@1/data@2")
    assert (target.operator_id, target.operator_type) == ("operator-oid", "User")
    assert target.branch == "main"
    assert result.state_bucket == "vtsstate"
    assert result.environment_variables == {"AZURE_CLIENT_ID": "c"}
    assert result.repository_variables == {"AZURE_TENANT_ID": "tenant-x"}
    assert result.environment_secrets == {} and result.repository_secrets == {}
    assert result.cloud_ids == {"subscription": SUB}


@pytest.mark.parametrize(
    ("member", "args"),
    [
        ("ship_hosts", (None, None, "prod", None, "c1")),
        ("require_admin_access", ()),
    ],
)
def test_members_still_to_come_refuse(tmp_path, member, args):
    with pytest.raises(Failure) as exc:
        getattr(AzureControlPlane(tmp_path, "prod"), member)(*args)
    assert exc.value.code == ExitCode.REFUSED
    assert "not yet available on Azure" in exc.value.message


def test_the_cli_provider_for_azure_is_the_control_plane(tmp_path):
    from vecten.deploy.control import register_cli_provider
    from vecten_shared.provider import get_provider

    register_cli_provider("azure")
    assert isinstance(get_provider("azure", tmp_path, "prod"), AzureControlPlane)


def _bootstrapped(root: Path, cloud_ids: dict) -> None:
    from vecten_shared.config import VectenConfig, save_config

    raw = {
        "users": 3,
        "project": {"name": "acme", "scaffold_version": "0.1.0"},
        "environments": {
            "prod": {"bootstrapped": True, "state_bucket": "vtsstate", "cloud_ids": cloud_ids}
        },
    }
    save_config(root, VectenConfig.model_validate(raw))


def test_secret_set_before_deploy_uses_the_recorded_vault_prefix(tmp_path, monkeypatch):
    shared = Path(__file__).parents[2] / "vecten-shared" / "tests" / "azure_fakes.py"
    spec = importlib.util.spec_from_file_location("vecten_shared_tests_azure_fakes", shared)
    fakes_kv = sys.modules.get("vecten_shared_tests_azure_fakes")
    if fakes_kv is None:
        fakes_kv = importlib.util.module_from_spec(spec)
        sys.modules["vecten_shared_tests_azure_fakes"] = fakes_kv
        spec.loader.exec_module(fakes_kv)
    fake = fakes_kv.FakeAzure().install(monkeypatch)
    fake.vaults["kvrecorded0001-platform"] = {}
    _bootstrapped(tmp_path, {"vault_prefix": "kvrecorded0001"})
    plane = AzureControlPlane(tmp_path, "prod")
    plane.put_secret("HUBSPOT_API_KEY", "v")
    assert fake.vaults["kvrecorded0001-platform"]["HUBSPOT-API-KEY"] == ["v"]
    assert plane.secret_id("HUBSPOT_API_KEY") == "kvrecorded0001-platform/HUBSPOT-API-KEY"


CLOUD_IDS = {
    "subscription": SUB,
    "tenant": "00000000-0000-0000-0000-00000000000b",
    "resource_group": "vecten-acme-prod",
    "state_group": "vecten-acme-prod-state",
    "state_account": "vtsstate",
    "backups_account": "vtbbackups",
    "env_account": "vteenv",
    "vault_prefix": "kvexample0001",
    "dns_zone_group": "dns",
    "writer_role": "00000000-0000-0000-0000-0000000000ff",
    "deploy_client": "client-deploy",
    "plan_client": "client-plan",
}


def _project_with_root(tmp_path: Path) -> AzureControlPlane:
    _bootstrapped(tmp_path, CLOUD_IDS)
    root = tmp_path / "deploy" / "terraform" / "azure"
    root.mkdir(parents=True)
    (root / "main.tf").write_text("")
    return AzureControlPlane(tmp_path, "prod")


def test_cloud_root_takes_the_bootstrap_names(tmp_path):
    (root,) = _project_with_root(tmp_path).terraform_roots("prod", cloud_only=True)
    assert root.name == "azure" and root.key == "prod/azure.tfstate"
    assert dict(root.extra_vars) == {
        "resource_group_name": "vecten-acme-prod",
        "vault_prefix": "kvexample0001",
        "storage_account_name": "vteenv",
        "dns_zone_resource_group": "dns",
        "blob_writer_role_id": f"/subscriptions/{SUB}/providers/Microsoft.Authorization"
        "/roleDefinitions/00000000-0000-0000-0000-0000000000ff",
    }


def test_backend_points_at_the_state_account(tmp_path):
    plane = _project_with_root(tmp_path)
    (root,) = plane.terraform_roots("prod", cloud_only=True)
    assert plane.backend_config("prod", root) == {
        "storage_account_name": "vtsstate",
        "container_name": "tfstate",
        "key": "prod/azure.tfstate",
    }


def test_terraform_env_on_the_laptop(tmp_path, monkeypatch):
    monkeypatch.delenv("ACTIONS_ID_TOKEN_REQUEST_URL", raising=False)
    monkeypatch.delenv("AZURE_CLIENT_ID", raising=False)
    assert _project_with_root(tmp_path).terraform_env() == {
        "ARM_SUBSCRIPTION_ID": SUB,
        "ARM_TENANT_ID": CLOUD_IDS["tenant"],
    }


def test_terraform_env_in_ci_signs_in_with_github(tmp_path, monkeypatch):
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "https://token.example/?x=1")
    monkeypatch.setenv("AZURE_CLIENT_ID", "client-deploy")
    assert _project_with_root(tmp_path).terraform_env() == {
        "ARM_SUBSCRIPTION_ID": SUB,
        "ARM_TENANT_ID": CLOUD_IDS["tenant"],
        "ARM_USE_OIDC": "true",
        "ARM_CLIENT_ID": "client-deploy",
    }


def test_an_unbootstrapped_environment_refuses(tmp_path):
    root = tmp_path / "deploy" / "terraform" / "azure"
    root.mkdir(parents=True)
    (root / "main.tf").write_text("")
    _bootstrapped(tmp_path, {})
    with pytest.raises(Failure) as exc:
        AzureControlPlane(tmp_path, "prod").terraform_roots("prod", cloud_only=True)
    assert (
        exc.value.code == ExitCode.PREREQUISITE
        and "vecten bootstrap --env prod" in exc.value.message
    )


def test_a_missing_root_refuses(tmp_path):
    _bootstrapped(tmp_path, CLOUD_IDS)
    with pytest.raises(Failure) as exc:
        AzureControlPlane(tmp_path, "prod").terraform_roots("prod", cloud_only=True)
    assert (
        exc.value.code == ExitCode.CONFIG and "deploy/terraform/azure/main.tf" in exc.value.message
    )
