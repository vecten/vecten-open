import importlib.util
import sys
from pathlib import Path

import pytest

from vecten.deploy.azure import bootstrap
from vecten.deploy.azure import control as azure_control
from vecten.deploy.azure.control import AzureControlPlane
from vecten.deploy.control import SUPPORTED_CLOUDS, ControlPlane, get_control_plane
from vecten_shared.output import ExitCode, Failure


def _fake_module():
    name = "vecten_tests_azure_arm_fake"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            name, Path(__file__).with_name("azure_arm_fake.py")
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


fakes = _fake_module()
SUB = "00000000-0000-0000-0000-00000000000a"


def test_azure_is_a_supported_cloud_with_its_control_plane(tmp_path):
    assert "azure" in SUPPORTED_CLOUDS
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
    monkeypatch.setattr(azure_control, "az_account", lambda: pytest.fail("az must not run in CI"))
    assert AzureControlPlane(tmp_path, "prod").check_login() == SUB


def test_check_login_asks_az_on_the_laptop(tmp_path, monkeypatch):
    fakes.FakeArm().install(monkeypatch)
    monkeypatch.delenv("AZURE_SUBSCRIPTION_ID", raising=False)
    monkeypatch.setattr(azure_control, "az_account", lambda: {"id": SUB, "tenantId": "t"})
    assert AzureControlPlane(tmp_path, "prod").check_login() == SUB


def test_no_login_exits_3(tmp_path, monkeypatch):
    monkeypatch.delenv("AZURE_SUBSCRIPTION_ID", raising=False)

    def no_login():
        raise Failure(ExitCode.PREREQUISITE, "not signed in to Azure; run `az login`")

    monkeypatch.setattr(azure_control, "az_account", no_login)
    with pytest.raises(Failure) as exc:
        AzureControlPlane(tmp_path, "prod").check_login()
    assert exc.value.code == ExitCode.PREREQUISITE and "az login" in exc.value.message


def test_bootstrap_env_hands_bootstrap_the_target(tmp_path, monkeypatch):
    arm = fakes.FakeArm().install(monkeypatch)
    arm.credential.claims = {"oid": "operator-oid", "idtyp": "user", "tid": "tenant-x"}
    monkeypatch.setenv("AZURE_SUBSCRIPTION_ID", SUB)
    monkeypatch.setattr(
        azure_control,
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

    monkeypatch.setattr(azure_control.bootstrap, "prepare", prepare)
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
        assert spec is not None and spec.loader is not None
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


READ_CURRENT_STORAGE = AzureControlPlane._current_storage_gb


@pytest.fixture(autouse=True)
def _no_storage_lookup(monkeypatch):
    # Most tests here plan without fakes of Azure; the one that reads the servers calls it.
    monkeypatch.setattr(AzureControlPlane, "_current_storage_gb", lambda self: {})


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
        "postgres_current_storage_gb": "{}",
    }


def test_backend_points_at_the_state_account(tmp_path):
    plane = _project_with_root(tmp_path)
    (root,) = plane.terraform_roots("prod", cloud_only=True)
    assert plane.backend_config("prod", root) == {
        "storage_account_name": "vtsstate",
        "container_name": "tfstate",
        "key": "prod/azure.tfstate",
    }


def test_terraform_env_holds_no_credential(tmp_path):
    # Its values are masked in Terraform's output as credentials; Azure's are IDs.
    assert _project_with_root(tmp_path).terraform_env() == {}


def test_the_roots_name_the_subscription_on_the_laptop(tmp_path, monkeypatch):
    for name in (
        "ACTIONS_ID_TOKEN_REQUEST_URL",
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
        "AZURE_CLIENT_ID",
    ):
        monkeypatch.delenv(name, raising=False)
    (root,) = _project_with_root(tmp_path).terraform_roots("prod", cloud_only=True)
    assert root.env == {"ARM_SUBSCRIPTION_ID": SUB, "ARM_TENANT_ID": CLOUD_IDS["tenant"]}
    assert root.secrets == ()


def test_the_roots_sign_in_with_github_in_ci(tmp_path, monkeypatch):
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "https://token.example/?x=1")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "runner-token")
    monkeypatch.setenv("AZURE_CLIENT_ID", "client-deploy")
    monkeypatch.setenv("AZURE_TENANT_ID", CLOUD_IDS["tenant"])
    (root,) = _project_with_root(tmp_path).terraform_roots("prod", cloud_only=True)
    assert root.env == {
        "ARM_SUBSCRIPTION_ID": SUB,
        "ARM_TENANT_ID": CLOUD_IDS["tenant"],
        "ARM_USE_OIDC": "true",
        "ARM_CLIENT_ID": "client-deploy",
    }


def test_ci_without_the_tenant_refuses_rather_than_borrow_the_cli_login(tmp_path, monkeypatch):
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "https://token.example/?x=1")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "runner-token")
    monkeypatch.setenv("AZURE_CLIENT_ID", "client-deploy")
    monkeypatch.delenv("AZURE_TENANT_ID", raising=False)
    with pytest.raises(Failure) as exc:
        _project_with_root(tmp_path).terraform_roots("prod", cloud_only=True)
    assert exc.value.code == ExitCode.CONFIG and "AZURE_TENANT_ID" in exc.value.message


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


def _blob_fake(monkeypatch):
    shared = Path(__file__).parents[2] / "vecten-shared" / "tests" / "azure_fakes.py"
    name = "vecten_shared_tests_azure_fakes"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, shared)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    fake = sys.modules[name].FakeAzure().install(monkeypatch)
    fake.container("vtsstate", "tfstate")
    fake.container("vteenv", "env")
    return fake


OUTPUTS = {
    "environment": {"value": "prod"},
    "region": {"value": "germanywestcentral"},
    "hosts": {
        "value": {
            "main": {
                "instance_id": "/subscriptions/s/resourceGroups/g/providers"
                "/Microsoft.Compute/virtualMachines/vm",
                "public_ip": "203.0.113.10",
                "components": ["platform", "mcp"],
                "hostnames": ["airflow.data.acme.com", "mcp.data.acme.com"],
            }
        }
    },
    "setup_host": {"value": "main"},
    "bucket": {"value": "az://vteenv/env"},
    "secret_prefix": {"value": "kvexample0001"},
    "postgres": {
        "value": {
            "state": {
                "host": "vecten-acme-prod-state-abcdef.postgres.database.azure.com",
                "port": 5432,
                "databases": ["airflow", "mcp_state", "warehouse"],
                "master_secret": "SETUP_STATE_ADMIN_PASSWORD",
            }
        }
    },
}


def test_outputs_round_trip_through_the_state_account(tmp_path, monkeypatch):
    fake = _blob_fake(monkeypatch)
    plane = _project_with_root(tmp_path)
    assert plane.stored_outputs() is None
    stored = plane.store_outputs(OUTPUTS)
    assert "prod/outputs.json" in fake.container("vtsstate", "tfstate")
    assert plane.outputs_location() == "az://vtsstate/tfstate/prod/outputs.json"
    fresh = AzureControlPlane(tmp_path, "prod")
    assert fresh.stored_outputs() == stored
    assert plane.forget_outputs() == []
    assert "prod/outputs.json" not in fake.container("vtsstate", "tfstate")
    assert AzureControlPlane(tmp_path, "prod").stored_outputs() is None


def test_another_environments_stored_outputs_refuse(tmp_path, monkeypatch):
    import json

    fake = _blob_fake(monkeypatch)
    other = {k: v["value"] for k, v in OUTPUTS.items()} | {"environment": "staging"}
    fake.container("vtsstate", "tfstate")["prod/outputs.json"] = json.dumps(other).encode()
    with pytest.raises(Failure) as exc:
        _project_with_root(tmp_path).stored_outputs()
    assert exc.value.code == ExitCode.TOOL_FAILED


def test_objects_are_read_from_the_bucket_and_the_state(tmp_path, monkeypatch):
    fake = _blob_fake(monkeypatch)
    plane = _project_with_root(tmp_path)
    plane.store_outputs(OUTPUTS)
    fake.container("vteenv", "env")["platform/logs/x.log"] = b"log"
    assert plane.read_object("platform/logs/x.log") == b"log"
    assert plane.read_object("platform/logs/missing.log") is None
    assert plane.read_state_object("prod/azure.tfstate") is None


def test_a_leased_state_blob_is_a_held_lock(tmp_path, monkeypatch):
    import base64
    import json

    fake = _blob_fake(monkeypatch)
    plane = _project_with_root(tmp_path)
    (root,) = plane.terraform_roots("prod", cloud_only=True)
    assert plane.state_lock(root) is None
    fake.container("vtsstate", "tfstate")["prod/azure.tfstate"] = b"{}"
    assert plane.state_lock(root) is None
    fake.leases[("vtsstate", "tfstate")] = {"prod/azure.tfstate"}
    info = {
        "Who": "runner@ci",
        "Operation": "OperationTypeApply",
        "Created": "2026-11-30T08:00:00Z",
    }
    fake.metadata[("vtsstate", "tfstate", "prod/azure.tfstate")] = {
        "terraformlockid": base64.b64encode(json.dumps(info).encode()).decode()
    }
    held = plane.state_lock(root)
    assert held is not None
    record, lock, remedy = held
    assert record == info
    assert lock == "az://vtsstate/tfstate/prod/azure.tfstate"
    assert "lease" in remedy and "prod/azure.tfstate" in remedy


def test_held_state_lock_names_the_azure_lease(tmp_path, monkeypatch):
    from vecten.deploy.control import held_state_lock

    fake = _blob_fake(monkeypatch)
    plane = _project_with_root(tmp_path)
    roots = plane.terraform_roots("prod", cloud_only=True)
    fake.container("vtsstate", "tfstate")["prod/azure.tfstate"] = b"{}"
    fake.leases[("vtsstate", "tfstate")] = {"prod/azure.tfstate"}
    with pytest.raises(Failure) as exc:
        held_state_lock(plane, "prod", roots)
    assert exc.value.code == ExitCode.REFUSED
    assert "az://vtsstate/tfstate/prod/azure.tfstate" in exc.value.message
    assert "break" in exc.value.message


def test_replacing_an_azure_vm_is_a_host_loss():
    from vecten.deploy.control import HOST_ADDRESS, HOST_TYPES

    assert "azurerm_linux_virtual_machine" in HOST_TYPES
    match = HOST_ADDRESS.fullmatch(
        'module.environment.module.host["main"].azurerm_linux_virtual_machine.this'
    )
    assert match and match[1] == "main"
    assert HOST_ADDRESS.fullmatch('module.environment.module.host["platform"].aws_instance.this')


SERVERS = (
    f"/subscriptions/{SUB}/resourceGroups/vecten-acme-prod"
    "/providers/Microsoft.DBforPostgreSQL/flexibleServers"
)
STANDARD = {
    **OUTPUTS,
    "postgres": {
        "value": {
            "state": {
                "host": "vecten-acme-prod-state-abcdef.postgres.database.azure.com",
                "port": 5432,
                "databases": ["airflow", "mcp_state"],
                "master_secret": "SETUP_STATE_ADMIN_PASSWORD",
            },
            "warehouse": {
                "host": "vecten-acme-prod-warehouse-abcdef.postgres.database.azure.com",
                "port": 5432,
                "databases": ["warehouse"],
                "master_secret": "SETUP_WAREHOUSE_ADMIN_PASSWORD",
            },
        }
    },
}


@pytest.fixture
def applied(tmp_path, monkeypatch):
    """A deployed standard environment: both fakes on one transport, the outputs stored."""
    import json

    data = _blob_fake(monkeypatch)
    arm = fakes.FakeArm().install_with(monkeypatch, data)
    data.vaults["kvexample0001-setup"] = {
        "SETUP-STATE-ADMIN-PASSWORD": [
            json.dumps({"username": "vecten_admin", "password": "state-pw"})
        ],
        "SETUP-WAREHOUSE-ADMIN-PASSWORD": [
            json.dumps({"username": "vecten_admin", "password": "warehouse-pw"})
        ],
    }
    for key in ("state", "warehouse"):
        arm.add(
            f"{SERVERS}/vecten-acme-prod-{key}-abcdef",
            {"properties": {"network": {"publicNetworkAccess": "Disabled"}}},
        )
    monkeypatch.setattr(
        azure_control, "check_tfvars", lambda root, config, env: {"region": "polandcentral"}
    )
    plane = _project_with_root(tmp_path)
    outputs = plane.store_outputs(STANDARD)
    return plane, outputs, arm, data


def test_admin_passwords_are_set_from_their_secrets(applied):
    plane, outputs, arm, _ = applied
    plane.after_cloud_apply(outputs)
    patches = {p.rsplit("/", 1)[-1]: b for m, p, b in arm.calls if m == "PATCH"}
    assert patches == {
        "vecten-acme-prod-state-abcdef": {"properties": {"administratorLoginPassword": "state-pw"}},
        "vecten-acme-prod-warehouse-abcdef": {
            "properties": {"administratorLoginPassword": "warehouse-pw"}
        },
    }


def test_a_missing_admin_secret_changes_no_server(applied):
    plane, outputs, arm, data = applied
    del data.vaults["kvexample0001-setup"]["SETUP-WAREHOUSE-ADMIN-PASSWORD"]
    with pytest.raises(Failure) as exc:
        plane.after_cloud_apply(outputs)
    assert exc.value.code == ExitCode.PREREQUISITE
    assert "SETUP_WAREHOUSE_ADMIN_PASSWORD" in exc.value.message
    assert [p for m, p, _ in arm.calls if m == "PATCH"] == []


def test_a_malformed_admin_secret_changes_no_server_and_leaks_nothing(applied):
    plane, outputs, arm, data = applied
    data.vaults["kvexample0001-setup"]["SETUP-STATE-ADMIN-PASSWORD"] = ["not-json-s3cr3t"]
    with pytest.raises(Failure) as exc:
        plane.after_cloud_apply(outputs)
    assert exc.value.code == ExitCode.TOOL_FAILED
    assert "s3cr3t" not in exc.value.message
    assert [p for m, p, _ in arm.calls if m == "PATCH"] == []


def test_public_access_left_open_without_the_opt_in_refuses(applied):
    plane, outputs, arm, _ = applied
    arm.get(f"{SERVERS}/vecten-acme-prod-warehouse-abcdef")["properties"]["network"][
        "publicNetworkAccess"
    ] = "Enabled"
    with pytest.raises(Failure) as exc:
        plane.after_cloud_apply(outputs)
    assert exc.value.code == ExitCode.REFUSED
    assert "vecten-acme-prod-warehouse-abcdef" in exc.value.message
    assert "database_public_cidrs" in exc.value.message


def test_public_access_with_the_opt_in_is_left_open(applied, monkeypatch):
    plane, outputs, arm, _ = applied
    monkeypatch.setattr(
        azure_control,
        "check_tfvars",
        lambda root, config, env: {"database_public_cidrs": ["203.0.113.7/32"]},
    )
    arm.get(f"{SERVERS}/vecten-acme-prod-state-abcdef")["properties"]["network"][
        "publicNetworkAccess"
    ] = "Enabled"
    plane.after_cloud_apply(outputs)


def test_nothing_to_lift_and_nothing_to_clear(applied):
    plane, _, arm, _ = applied
    (root,) = plane.terraform_roots("prod", cloud_only=True)
    before = len(arm.calls)
    plane.check_refresh_safe()
    plane.before_cloud_apply()
    assert plane.lift_protection(None, root, ["x"], checked=set(), absent=[]) is root
    assert len(arm.calls) == before


def test_admin_access_needs_the_public_opt_in(applied, monkeypatch):
    plane, _, _, _ = applied
    with pytest.raises(Failure) as exc:
        plane.require_admin_access()
    assert exc.value.code == ExitCode.REFUSED and "database_public_cidrs" in exc.value.message
    monkeypatch.setattr(
        azure_control,
        "check_tfvars",
        lambda root, config, env: {"database_public_cidrs": ["203.0.113.7/32"]},
    )
    plane.require_admin_access()


def test_master_credential_reads_the_admin_secret(applied):
    plane, outputs, _, _ = applied
    assert plane.master_credential(outputs.postgres["warehouse"]) == (
        "vecten_admin",
        "warehouse-pw",
    )


def test_admin_connection_verifies_the_server_name_against_public_roots(applied):
    import certifi

    plane, outputs, arm, _ = applied
    instance = outputs.postgres["warehouse"]
    before = len(arm.calls)
    with plane.admin_connection(outputs, instance) as settings:
        assert settings == {
            "host": "vecten-acme-prod-warehouse-abcdef.postgres.database.azure.com",
            "port": 5432,
            "sslmode": "verify-full",
            "sslrootcert": certifi.where(),
        }
    assert len(arm.calls) == before


def test_an_admin_secret_that_is_not_set_says_so(applied):
    plane, outputs, arm, data = applied
    del data.vaults["kvexample0001-setup"]["SETUP-STATE-ADMIN-PASSWORD"]
    with pytest.raises(Failure) as exc:
        plane.after_cloud_apply(outputs)
    assert "SETUP_STATE_ADMIN_PASSWORD is not set" in exc.value.message


@pytest.mark.parametrize("network", [None, {}, {"publicNetworkAccess": "Unknown"}])
def test_a_server_whose_public_access_reads_unknown_refuses_before_any_password(applied, network):
    plane, outputs, arm, _ = applied
    arm.get(f"{SERVERS}/vecten-acme-prod-state-abcdef")["properties"]["network"] = network
    with pytest.raises(Failure) as exc:
        plane.after_cloud_apply(outputs)
    assert exc.value.code == ExitCode.REFUSED
    assert "vecten-acme-prod-state-abcdef" in exc.value.message
    assert [c for c in arm.calls if c[0] == "PATCH"] == []


def test_a_missing_state_container_is_an_error_not_an_absent_lock(tmp_path, monkeypatch):
    fake = _blob_fake(monkeypatch)
    del fake.blobs[("vtsstate", "tfstate")]
    plane = _project_with_root(tmp_path)
    (root,) = plane.terraform_roots("prod", cloud_only=True)
    with pytest.raises(Failure) as exc:
        plane.state_lock(root)
    assert exc.value.code == ExitCode.TOOL_FAILED
    assert plane.forget_outputs() != []


def test_ship_hosts_records_each_hosts_identity_in_its_bundle(applied, monkeypatch, tmp_path):
    from vecten.deploy.azure import ship as ship_mod

    plane, outputs, arm, data = applied
    built, shipped = [], []
    monkeypatch.setattr(ship_mod, "host_client_id", lambda arm_client, vm: f"client-of-{vm[-2:]}")

    def build(project_root, config, env, outputs_, host, commit, out_dir, **kwargs):
        built.append((host, kwargs.get("host_extra")))
        path = out_dir / f"{host}.tar.gz"
        path.write_bytes(b"b")
        return path

    monkeypatch.setattr(azure_control, "build_host_bundle", build)
    monkeypatch.setattr(azure_control, "prepare_bundle_metadata", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(
        ship_mod,
        "ship_host",
        lambda outputs_, host, bundle, commit, client, *, prepare: (
            shipped.append((host, client, prepare)) or ["v1"]
        ),
    )
    hosts = plane.ship_hosts(tmp_path, plane.config(), "prod", outputs, "c" * 40, sources={})
    assert hosts == ["main"]
    assert built == [("main", {"client_id": "client-of-vm"})]
    ((host, client, prepare),) = shipped
    assert (host, client) == ("main", "client-of-vm")
    data.vaults["kvexample0001-platform"] = {}
    prepare()
    assert len(data.vaults["kvexample0001-platform"]) == 5
    assert plane.orphaned_volumes == {"main": ["v1"]}


def test_airflow_secrets_are_generated_only_where_unset(applied):
    from cryptography.fernet import Fernet

    from vecten.deploy.shipping import ensure_airflow_secrets
    from vecten.deploy.vm.apply import AIRFLOW_APP_SECRETS

    plane, _, _, data = applied
    vault = data.vaults["kvexample0001-platform"] = {
        "AIRFLOW-JWT-SECRET": ["kept"],
        # What Terraform leaves for a secret nobody has generated yet.
        "AIRFLOW-FERNET-KEY": ["unset"],
    }
    data.content_types[("kvexample0001-platform", "AIRFLOW-FERNET-KEY")] = "vecten/unset"
    ensure_airflow_secrets(plane)
    values = {name: plane.get_secret(name) for name in AIRFLOW_APP_SECRETS}
    assert values["AIRFLOW_JWT_SECRET"] == "kept"
    Fernet(values["AIRFLOW_FERNET_KEY"])
    assert len(set(values.values())) == len(AIRFLOW_APP_SECRETS)
    before = {name: list(versions) for name, versions in vault.items()}
    ensure_airflow_secrets(plane)
    assert vault == before


def test_an_unreadable_airflow_secret_is_not_replaced(applied, monkeypatch):
    from vecten.deploy.shipping import ensure_airflow_secrets

    plane, *_ = applied

    def refused(name):
        raise Failure(ExitCode.TOOL_FAILED, "Key Vault GetSecret failed")

    monkeypatch.setattr(plane, "get_secret", refused)
    monkeypatch.setattr(plane, "put_secret", lambda name, value: pytest.fail("overwrote a secret"))
    with pytest.raises(Failure):
        ensure_airflow_secrets(plane)


def test_final_snapshots_are_the_setup_hosts_dumps(applied, monkeypatch):
    from datetime import UTC, datetime

    from vecten.deploy.azure import ship as ship_mod

    plane, outputs, arm, _ = applied
    seen = {}

    def dumps(outputs_, project, env, now, backups, paths, *, on_created, absent):
        seen.update(project=project, env=env, backups=backups, paths=paths)
        on_created("az://vtbbackups/backups/x")
        return ["az://vtbbackups/backups/x"]

    monkeypatch.setattr(ship_mod, "final_dumps", dumps)
    created, absent, expires = [], [], {}
    names = plane.final_snapshots(
        outputs,
        datetime(2026, 11, 30, tzinfo=UTC),
        on_created=created.append,
        absent=absent,
        expires=expires,
    )
    assert names == created == ["az://vtbbackups/backups/x"]
    assert expires == {}
    assert seen["backups"] == "vtbbackups"
    assert seen["project"] == "acme" and seen["env"] == "prod"
    assert seen["paths"] == {
        "state": f"{SERVERS}/vecten-acme-prod-state-abcdef",
        "warehouse": f"{SERVERS}/vecten-acme-prod-warehouse-abcdef",
    }


def test_an_environment_ending_in_state_is_refused(tmp_path):
    with pytest.raises(Failure) as exc:
        AzureControlPlane(tmp_path, "qa-state")
    assert exc.value.code == ExitCode.USAGE and "-state" in exc.value.message


def test_the_operators_listing_reports_a_vault_that_refuses_it(tmp_path, monkeypatch):
    shared = Path(__file__).parents[2] / "vecten-shared" / "tests" / "azure_fakes.py"
    spec = importlib.util.spec_from_file_location("vecten_shared_tests_azure_fakes", shared)
    fakes_kv = sys.modules.get("vecten_shared_tests_azure_fakes")
    if fakes_kv is None:
        assert spec is not None and spec.loader is not None
        fakes_kv = importlib.util.module_from_spec(spec)
        sys.modules["vecten_shared_tests_azure_fakes"] = fakes_kv
        spec.loader.exec_module(fakes_kv)
    fake = fakes_kv.FakeAzure().install(monkeypatch)
    for scope in ("platform", "mcp", "deploy", "admin", "setup"):
        fake.vaults[f"kvrecorded0001-{scope}"] = {}
    fake.forbidden = {"kvrecorded0001-admin"}
    _bootstrapped(tmp_path, {"vault_prefix": "kvrecorded0001"})
    with pytest.raises(Failure) as exc:
        AzureControlPlane(tmp_path, "prod").list_secrets()
    assert exc.value.code == ExitCode.TOOL_FAILED and "GetSecrets" in exc.value.message


def test_the_plan_identity_finds_each_servers_storage_without_reading_a_blob(tmp_path, monkeypatch):
    # The plan identity reads the environment's group as Reader and no blob but the state's.
    monkeypatch.setattr(AzureControlPlane, "_current_storage_gb", READ_CURRENT_STORAGE)
    data = _blob_fake(monkeypatch)
    data.fail = (403, "AuthorizationPermissionMismatch", "plan identity")
    arm = fakes.FakeArm().install_with(monkeypatch, data)
    arm.add(
        f"{SERVERS}/vecten-acme-prod-state-vteenv",
        {"properties": {"storage": {"storageSizeGB": 32}}},
    )
    arm.add(
        f"{SERVERS}/vecten-acme-prod-warehouse-vteenv",
        {"properties": {"storage": {"storageSizeGB": 512}}},
    )
    # A server of another environment in the group, and one still creating, are left alone.
    arm.add(
        f"{SERVERS}/vecten-acme-qa-warehouse-zzzzzz",
        {"properties": {"storage": {"storageSizeGB": 64}}},
    )
    arm.add(f"{SERVERS}/vecten-acme-prod-state-other1", {"properties": {}})
    (root,) = _project_with_root(tmp_path).terraform_roots("prod", cloud_only=True)
    assert dict(root.extra_vars)["postgres_current_storage_gb"] == '{"state":32,"warehouse":512}'
    assert not [call for call in data.calls if "blob.core.windows.net" in call[1]]


def test_no_server_yet_asks_for_the_tiers_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(AzureControlPlane, "_current_storage_gb", READ_CURRENT_STORAGE)
    data = _blob_fake(monkeypatch)
    fakes.FakeArm().install_with(monkeypatch, data)
    (root,) = _project_with_root(tmp_path).terraform_roots("prod", cloud_only=True)
    assert dict(root.extra_vars)["postgres_current_storage_gb"] == "{}"


def test_the_cloud_root_takes_the_current_storage_as_a_var(tmp_path, monkeypatch):
    monkeypatch.setattr(AzureControlPlane, "_current_storage_gb", lambda self: {"state": 64})
    (root,) = _project_with_root(tmp_path).terraform_roots("prod", cloud_only=True)
    assert dict(root.extra_vars)["postgres_current_storage_gb"] == '{"state":64}'
