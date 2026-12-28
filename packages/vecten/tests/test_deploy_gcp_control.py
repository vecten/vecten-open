"""The Google Cloud control plane against an in-process Google."""

from __future__ import annotations

import base64
import functools
import importlib.util
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from vecten.deploy.control import (
    ControlPlane,
    destroy_environment,
    get_control_plane,
    held_state_lock,
    register_cli_provider,
)
from vecten.deploy.gcp import api as api_module
from vecten.deploy.gcp import bootstrap, sql
from vecten.deploy.gcp import control as gcp_control
from vecten.deploy.gcp.control import GcpControlPlane, terraform_secrets
from vecten_shared.config import VectenConfig, load_config, save_config
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import get_provider

ROOT = Path(__file__).parents[3]
NOW = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
STATE, WAREHOUSE = "vecten-acme-prod-state", "vecten-acme-prod-warehouse"
CLOUD_IDS = {
    "project": "example-project",
    "project_number": "123456789012",
    "host_platform": "platform",
    "host_mcp": "mcp",
    "dns_zone": "example.com",
    "dns_zone_name": "example-com",
    "dns_place_1_project": "example-project",
    "dns_place_1_zone": "example-com",
    "dns_place_1_domain": "data.example.com",
}
TFVARS = {
    "region": "europe-west3",
    "gcp_project": "example-project",
    "domain": "data.example.com",
    "dns_zone": "example.com",
    "components": ["platform", "mcp"],
    "profile": "standard",
}
HOST = "abc123.def456.europe-west3.sql-psa.goog."


def _load_fake():
    # The other test directories have same-named helpers, so an import by name takes
    # whichever one pytest imported first.
    name = "vecten_tests_gcp_api_fake"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            name, Path(__file__).with_name("gcp_api_fake.py")
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


fake = _load_fake()


class Store:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def get(self, key):
        return self.objects.get(key)

    def put(self, key, data):
        self.objects[key] = data

    def delete(self, key):
        self.objects.pop(key, None)


def _instance(public: bool | None = False) -> dict:
    settings: dict = {"retainBackupsOnDelete": True, "ipConfiguration": {}}
    if public is not None:
        settings["ipConfiguration"]["ipv4Enabled"] = public
    addresses = [{"type": "PRIVATE", "ipAddress": "10.0.0.3"}]
    if public:
        addresses += [
            {"type": "OUTGOING", "ipAddress": "203.0.113.8"},
            {"type": "PRIMARY", "ipAddress": "203.0.113.9"},
        ]
    return {"settings": settings, "ipAddresses": addresses}


def _postgres(key: str, databases: list[str]) -> dict:
    return {
        "host": HOST,
        "port": 5432,
        "databases": databases,
        "master_secret": f"SETUP_{key.upper()}_ADMIN_PASSWORD",
        "address": "10.0.0.3" if key == "state" else "10.0.0.4",
    }


OUTPUTS = {
    "environment": {"value": "prod"},
    "region": {"value": "europe-west3"},
    "hosts": {
        "value": {
            "mcp": {
                "instance_id": "https://www.googleapis.com/compute/v1/projects/example-project"
                "/zones/europe-west3-a/instances/vecten-acme-prod-mcp",
                "public_ip": "203.0.113.10",
                "components": ["mcp"],
                "hostnames": ["mcp.data.example.com"],
            }
        }
    },
    "setup_host": {"value": "mcp"},
    "bucket": {"value": "gs://vecten-acme-prod-123456789012"},
    "secret_prefix": {"value": "vecten-acme-prod"},
    "postgres": {
        "value": {
            "state": _postgres("state", ["airflow", "mcp_state"]),
            "warehouse": _postgres("warehouse", ["warehouse"]),
        }
    },
}


@pytest.fixture
def cloud(monkeypatch):
    cloud = fake.FakeCloud().install(monkeypatch)
    timed = functools.partial(api_module.Api, sleep=cloud.sleep, clock=cloud.clock)
    monkeypatch.setattr(gcp_control, "Api", timed)
    for key, name in (("STATE", STATE), ("WAREHOUSE", WAREHOUSE)):
        cloud.instances[name] = _instance()
        value = json.dumps({"username": "vecten_admin", "password": f"{key.lower()}-pw"})
        cloud.secrets[f"vecten-acme-prod-setup-SETUP_{key}_ADMIN_PASSWORD"] = [
            base64.b64encode(value.encode()).decode()
        ]
    return cloud


@pytest.fixture
def tfvars(monkeypatch):
    values = dict(TFVARS)
    monkeypatch.setattr(gcp_control, "check_tfvars", lambda root, config, env: dict(values))
    return values


@pytest.fixture
def plane(tmp_path, monkeypatch, cloud, tfvars):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    raw = {
        "users": 3,
        "project": {"name": "acme", "scaffold_version": "0.1.0"},
        "environments": {
            "prod": {"bootstrapped": True, "state_bucket": "tfstate-x", "cloud_ids": CLOUD_IDS}
        },
    }
    save_config(tmp_path, VectenConfig.model_validate(raw))
    root = tmp_path / "deploy" / "terraform" / "gcp"
    root.mkdir(parents=True)
    (root / "main.tf").write_text("")
    made = GcpControlPlane(tmp_path, "prod")
    store = Store()
    monkeypatch.setattr(made, "_state", lambda: store)
    return made


def test_gcp_is_a_supported_cloud_with_its_control_plane(tmp_path):
    plane = get_control_plane("gcp", tmp_path, "prod")
    assert isinstance(plane, GcpControlPlane)
    assert isinstance(plane, ControlPlane)
    assert plane.cloud == "gcp" and plane.cloud_only_plans_refresh is True
    assert plane.guarded_resources == ()
    register_cli_provider("gcp")
    assert isinstance(get_provider("gcp", tmp_path, "prod"), GcpControlPlane)


# --- bootstrap ---------------------------------------------------------------------------------


def test_bootstrap_env_hands_bootstrap_the_target(plane, tfvars, monkeypatch):
    seen = {}

    def prepare(api, target, recorded):
        seen.update(api=api, target=target, recorded=recorded)
        return bootstrap.Prepared(
            state_bucket="tfstate-x",
            cloud_ids={"project": "example-project"},
            environment_variables={"VECTEN_GCP_PROJECT": "example-project"},
            repository_variables={},
            report={"created": [], "rights_pending": ["databases"]},
        )

    monkeypatch.setattr(bootstrap, "prepare", prepare)
    monkeypatch.setattr(
        gcp_control,
        "environment_projects",
        lambda root: {"prod": "example-project", "dev": "example-dev"},
    )
    made = plane.bootstrap_env(
        "prod", "acme/data", "main", "user:ana@example.com", subject_prefixes=["repo:acme/data"]
    )
    target = seen["target"]
    assert seen["api"].project == target.gcp_project == "example-project"
    assert target.dns_zone_project == "example-project"
    assert target.operator == "user:ana@example.com"
    assert target.others == {"dev": "example-dev"}
    assert seen["recorded"] == CLOUD_IDS
    assert made.environment_variables == {"VECTEN_GCP_PROJECT": "example-project"}
    assert "rights_pending" not in made.report
    assert "databases" in made.report["warnings"][0]


# --- Terraform ---------------------------------------------------------------------------------


def test_the_cloud_root_takes_what_bootstrap_recorded(plane):
    (root,) = plane.terraform_roots("prod")
    given = dict(root.extra_vars)
    assert given["dns_zone_name"] == "example-com"
    at = "@example-project.iam.gserviceaccount.com"
    assert json.loads(given["host_accounts"]) == {
        host: {"host": f"vecten-{host}-host{at}", "runtime": f"vecten-{host}-run{at}"}
        for host in ("platform", "mcp")
    }
    assert plane.backend_config("prod", root) == {"bucket": "tfstate-x", "prefix": "prod/gcp"}
    assert root.env == {"GOOGLE_PROJECT": "example-project"}


def test_a_persons_login_counts_terraforms_calls_against_the_project(plane, monkeypatch):
    monkeypatch.setattr(gcp_control.google_clients, "is_person", lambda found: True)
    (root,) = plane.terraform_roots("prod")
    assert root.env == {
        "GOOGLE_PROJECT": "example-project",
        "USER_PROJECT_OVERRIDE": "true",
        "GOOGLE_BILLING_PROJECT": "example-project",
    }


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"profile": "minimal"}, "main (platform and mcp)"),
        ({"components": ["platform"]}, "platform (platform), and"),
        ({"dns_zone": "data.example.com"}, "'data.example.com'"),
        ({"domain": "new.example.com"}, "new.example.com"),
        ({"dns_zone_project": "example-dns"}, "data.example.com"),
        ({"gcp_project": "example-other"}, "example-other"),
    ],
)
def test_more_than_bootstrap_prepared_is_refused_before_terraform(plane, tfvars, change, named):
    tfvars.update(change)
    with pytest.raises(Failure) as exc:
        plane.terraform_roots("prod")
    assert exc.value.code == ExitCode.PREREQUISITE
    assert named in exc.value.message
    assert "vecten bootstrap --env prod" in exc.value.message


def test_a_component_added_to_the_one_host_needs_bootstrap_again(plane, tfvars):
    config = load_config(plane.project_root)
    ids = config.environments["prod"].cloud_ids
    kept = {k: v for k, v in ids.items() if not k.startswith("host_")}
    config.environments["prod"].cloud_ids = {**kept, "host_main": "platform"}
    save_config(plane.project_root, config)
    tfvars.update(profile="minimal", components=["platform"])
    assert plane.terraform_roots("prod")
    tfvars["components"] = ["platform", "mcp"]
    with pytest.raises(Failure) as exc:
        plane.terraform_roots("prod")
    assert exc.value.code == ExitCode.PREREQUISITE
    assert exc.value.details["prepared"] == {"main": ["platform"]}


def test_destroy_needs_no_new_preparation_but_the_same_project(plane, tfvars):
    tfvars.update(profile="minimal", domain="new.example.com")
    assert plane.terraform_roots("prod", read_only=True)
    tfvars["gcp_project"] = "example-other"
    with pytest.raises(Failure):
        plane.terraform_roots("prod", read_only=True)


def test_an_unbootstrapped_environment_refuses(plane):
    config = load_config(plane.project_root)
    config.environments["prod"].cloud_ids = {}
    save_config(plane.project_root, config)
    with pytest.raises(Failure) as exc:
        plane.terraform_roots("prod")
    assert exc.value.code == ExitCode.PREREQUISITE
    assert "vecten bootstrap --env prod" in exc.value.message


def test_a_held_state_lock_is_named(plane):
    (root,) = plane.terraform_roots("prod")
    assert plane.state_lock(root) is None
    lock = {"Who": "ana@laptop", "Operation": "OperationTypeApply", "Created": "2026-03-04"}
    plane._state().put("prod/gcp/default.tflock", json.dumps(lock).encode())
    with pytest.raises(Failure) as exc:
        held_state_lock(plane, "prod", [root])
    assert exc.value.code == ExitCode.REFUSED
    assert exc.value.details["lock"] == "gs://tfstate-x/prod/gcp/default.tflock"
    assert exc.value.details["who"] == "ana@laptop"
    plane._state().put("prod/gcp/default.tflock", b"cut off")
    with pytest.raises(Failure):
        held_state_lock(plane, "prod", [root])


def test_outputs_round_trip_and_are_forgotten(plane):
    outputs = plane.store_outputs(OUTPUTS)
    assert outputs.postgres["state"].address == "10.0.0.3"
    fresh = GcpControlPlane(plane.project_root, "prod")
    fresh._state = plane._state
    assert fresh.stored_outputs() == outputs
    assert plane.forget_outputs() == []
    assert plane.stored_outputs() is None


# --- after the apply ---------------------------------------------------------------------------


def test_admin_passwords_are_set_from_their_secrets(plane, cloud):
    plane.after_cloud_apply(plane.store_outputs(OUTPUTS))
    assert cloud.passwords == {
        (STATE, "vecten_admin"): "state-pw",
        (WAREHOUSE, "vecten_admin"): "warehouse-pw",
    }


def test_a_missing_admin_secret_changes_no_instance(plane, cloud):
    cloud.secrets["vecten-acme-prod-setup-SETUP_WAREHOUSE_ADMIN_PASSWORD"] = []
    with pytest.raises(Failure) as exc:
        plane.after_cloud_apply(plane.store_outputs(OUTPUTS))
    assert exc.value.code == ExitCode.PREREQUISITE
    assert cloud.passwords == {}


def test_a_malformed_admin_secret_leaks_nothing(plane, cloud):
    cloud.secrets["vecten-acme-prod-setup-SETUP_STATE_ADMIN_PASSWORD"] = [
        base64.b64encode(b"hunter2").decode()
    ]
    with pytest.raises(Failure) as exc:
        plane.after_cloud_apply(plane.store_outputs(OUTPUTS))
    assert "hunter2" not in exc.value.message and cloud.passwords == {}


@pytest.mark.parametrize("public", [True, None])
def test_a_public_address_nobody_asked_for_refuses_before_any_password(plane, cloud, public):
    cloud.instances[WAREHOUSE] = _instance(public)
    with pytest.raises(Failure) as exc:
        plane.after_cloud_apply(plane.store_outputs(OUTPUTS))
    assert exc.value.code == ExitCode.REFUSED
    assert exc.value.details == {"instances": [WAREHOUSE]}
    assert cloud.passwords == {}


def test_a_public_address_with_the_opt_in_is_left_open(plane, cloud, tfvars):
    tfvars["database_public_cidrs"] = ["203.0.113.7/32"]
    cloud.instances[WAREHOUSE] = _instance(public=True)
    plane.after_cloud_apply(plane.store_outputs(OUTPUTS))
    assert len(cloud.passwords) == 2


def test_a_password_waits_for_a_change_still_running(plane, cloud):
    cloud.fail["/users"] = [fake.Refused(409, "ABORTED")]
    sql.set_password(plane._api(), STATE, "vecten_admin", "new")
    assert cloud.passwords[STATE, "vecten_admin"] == "new"
    assert cloud.slept >= sql.POLL_SECONDS


def test_an_operation_that_fails_is_a_failure(plane, cloud):
    cloud.operation_error = "INTERNAL_ERROR"
    with pytest.raises(Failure) as exc:
        sql.set_password(plane._api(), STATE, "vecten_admin", "new")
    assert exc.value.code == ExitCode.TOOL_FAILED and "INTERNAL_ERROR" in exc.value.message
    assert "new" not in exc.value.message


# --- admin access ------------------------------------------------------------------------------


def test_admin_access_needs_the_public_opt_in(plane, tfvars):
    with pytest.raises(Failure) as exc:
        plane.require_admin_access()
    assert exc.value.code == ExitCode.REFUSED
    assert "database_public_cidrs" in exc.value.message
    tfvars["database_public_cidrs"] = ["203.0.113.7/32"]
    plane.require_admin_access()


def test_admin_connection_checks_the_name_on_the_current_address(plane, cloud, monkeypatch):
    regions = []

    def fetch(region):
        regions.append(region)
        return b"-----BEGIN CERTIFICATE-----\nAA==\n-----END CERTIFICATE-----\n"

    monkeypatch.setattr(sql, "fetch_ca_bundle", fetch)
    outputs = plane.store_outputs(OUTPUTS)
    warehouse = outputs.postgres["warehouse"]
    with pytest.raises(Failure) as exc, plane.admin_connection(outputs, warehouse):
        pass
    assert exc.value.code == ExitCode.REFUSED and "vecten deploy" in exc.value.message
    cloud.instances[WAREHOUSE] = _instance(public=True)
    with plane.admin_connection(outputs, warehouse) as reach:
        bundle = Path(reach.pop("sslrootcert"))
        assert bundle.read_bytes().startswith(b"-----BEGIN CERTIFICATE")
        assert reach == {
            "host": HOST,
            "hostaddr": "203.0.113.9",
            "port": 5432,
            "sslmode": "verify-full",
        }
    assert not bundle.exists() and regions == ["europe-west3"]


# --- secrets -----------------------------------------------------------------------------------


def test_secret_set_before_the_first_deploy_makes_the_secret_in_the_region(plane, cloud):
    plane.put_secret("HUBSPOT_API_KEY", "one")
    plane.put_secret("HUBSPOT_API_KEY", "two")
    assert plane.get_secret("HUBSPOT_API_KEY") == "two"
    (made,) = [c for c in cloud.calls if c[0] == "POST" and c[1].endswith("/secrets")]
    replicas = made[2]["replication"]["userManaged"]["replicas"]
    assert replicas == [{"location": "europe-west3"}]


def test_a_secret_terraform_creates_waits_for_the_deploy(plane, cloud):
    with pytest.raises(Failure) as exc:
        plane.put_secret("MCP_SIGNING_KEY", "x")
    assert exc.value.code == ExitCode.PREREQUISITE and "vecten deploy" in exc.value.message
    assert "vecten-acme-prod-mcp-MCP_SIGNING_KEY" not in cloud.secrets


def test_an_existing_warehouses_provisioner_password_can_be_stored(plane, cloud):
    config = load_config(plane.project_root)
    config.components = ["mcp"]
    save_config(plane.project_root, config)
    plane._config = None
    plane.put_secret("MCP_PROVISIONER_PASSWORD", "theirs")
    assert plane.get_secret("MCP_PROVISIONER_PASSWORD") == "theirs"


def _module_secrets(components: set[str], warehouse: str) -> set[str]:
    """The names terraform/gcp/secrets.tf declares, by the conditions it lists them under."""
    text = (ROOT / "terraform/gcp/secrets.tf").read_text().split("shell_secrets ")[0]
    facts = {
        "local.has_platform": "platform" in components,
        "local.has_mcp": "mcp" in components,
        "local.managed_warehouse": "platform" in components and warehouse == "postgres",
    }
    names: set[str] = set()
    for condition, listed in re.findall(r"((?:local\.\w+(?: && )?)+) \? \[(.*?)\]", text, re.S):
        if all(facts[c] for c in condition.split(" && ")):
            names |= set(re.findall(r'"(?:platform|mcp)/([A-Z_]+)"', listed))
    return names


@pytest.mark.parametrize("warehouse", ["postgres", "snowflake", "bigquery"])
@pytest.mark.parametrize("components", [{"platform", "mcp"}, {"platform"}, {"mcp"}])
def test_the_secrets_terraform_creates_match_the_module(components, warehouse):
    declared = _module_secrets(components, warehouse)
    assert declared and declared == terraform_secrets(components, warehouse)


# --- destroy -----------------------------------------------------------------------------------


def _snapshots(plane, absent=None) -> tuple[list[str], list[str]]:
    created: list[str] = []
    kept = plane.final_snapshots(
        plane.store_outputs(OUTPUTS),
        NOW,
        on_created=created.append,
        absent=[] if absent is None else absent,
        expires={},
    )
    return kept, created


def test_final_snapshots_are_project_backups_waited_for(plane, cloud):
    kept, created = _snapshots(plane)
    assert kept == created == [b["name"] for b in cloud.backups]
    assert [b["instance"] for b in cloud.backups] == [STATE, WAREHOUSE]
    assert not any("ttlDays" in b or "expiryTime" in b for b in cloud.backups)


def test_an_instance_already_gone_is_reported_absent(plane, cloud):
    del cloud.instances[STATE]
    absent: list[str] = []
    kept, _ = _snapshots(plane, absent)
    assert absent == [STATE] and len(kept) == 1


def test_an_instance_that_would_drop_its_backups_refuses_before_the_first(plane, cloud):
    cloud.instances[WAREHOUSE]["settings"]["retainBackupsOnDelete"] = False
    with pytest.raises(Failure) as exc:
        _snapshots(plane)
    assert exc.value.code == ExitCode.REFUSED
    assert exc.value.details == {"instance": WAREHOUSE}
    assert cloud.backups == []


class ReadsStateOnly:
    """Terraform that lists the state and fails the test on anything that could change a cloud."""

    keys: tuple[str, ...] = ("state", "warehouse")

    def which(self):
        return "/usr/local/bin/terraform"

    def run(self, args, cwd, env=None):
        assert args[0] == "init" or args[:2] == ["state", "list"], args
        module = "module.environment.module.postgres"
        lines = [f'{module}["{k}"].google_sql_database_instance.this\n' for k in self.keys]
        return subprocess.CompletedProcess(args, 0, "".join(lines), "")


def test_destroy_refuses_a_database_the_outputs_do_not_name(plane, cloud):
    outputs = plane.store_outputs(OUTPUTS)
    del outputs.postgres["warehouse"]
    with pytest.raises(Failure) as exc:
        destroy_environment(
            plane, "prod", ReadsStateOnly(), delete_data=False, outputs=outputs, now=NOW
        )
    assert exc.value.code == ExitCode.REFUSED
    assert exc.value.details == {"instances": ["warehouse"]}
    assert "vecten deploy --env prod" in exc.value.message
    assert cloud.backups == []


def test_destroy_refuses_a_database_added_during_the_backups(plane, cloud):
    outputs = plane.store_outputs(OUTPUTS)
    del outputs.postgres["warehouse"]
    terraform = ReadsStateOnly()
    terraform.keys = ("state",)

    def added(line):
        terraform.keys = ("state", "warehouse")

    with pytest.raises(Failure) as exc:
        destroy_environment(
            plane, "prod", terraform, delete_data=False, outputs=outputs, notify=added, now=NOW
        )
    assert exc.value.details == {"instances": ["warehouse"]}


@pytest.mark.parametrize("broken", ["state", "operation", "refused"])
def test_destroy_stops_when_a_backup_fails(plane, cloud, broken):
    if broken == "state":
        cloud.backup_state = "FAILED"
    elif broken == "operation":
        cloud.operation_error = "INTERNAL_ERROR"
    else:
        cloud.fail["/backups"] = [fake.Refused(403, "PERMISSION_DENIED")]

    with pytest.raises(Failure) as exc:
        destroy_environment(
            plane,
            "prod",
            ReadsStateOnly(),
            delete_data=False,
            outputs=plane.store_outputs(OUTPUTS),
            now=NOW,
        )
    assert exc.value.code == ExitCode.REFUSED
    assert exc.value.details == {"instance": STATE}
    assert "Nothing was destroyed" in exc.value.message


def test_protection_is_lifted_only_on_what_still_exists(plane, cloud, monkeypatch):
    applied = {}

    def apply(terraform, root, targets):
        applied.update(root=root, targets=targets)

    monkeypatch.setattr(gcp_control, "apply_update_only", apply)
    del cloud.instances[STATE]
    module = "module.environment.module.postgres"
    bucket = "module.environment.google_storage_bucket.artifacts"
    state = [
        "module.environment.google_compute_network.this",
        bucket,
        f'{module}["state"].google_sql_database_instance.this',
        f'{module}["warehouse"].google_sql_database_instance.this',
    ]
    (root,) = plane.terraform_roots("prod")
    absent: list[str] = []
    lifted = plane.lift_protection(None, root, state, checked=set(), absent=absent)
    assert ("destroying", "true") in lifted.extra_vars and applied["root"] is lifted
    assert applied["targets"] == [bucket, state[3]]
    assert absent == [STATE]


def test_the_bucket_address_is_the_modules():
    text = (ROOT / "terraform/gcp/bucket.tf").read_text()
    assert 'resource "google_storage_bucket" "artifacts"' in text


def test_shipping_is_refused(plane):
    with pytest.raises(Failure) as exc:
        plane.ship_hosts(
            plane.project_root, plane.config(), "prod", plane.store_outputs(OUTPUTS), "a" * 40
        )
    assert exc.value.code == ExitCode.CONFIG and "cannot ship" in exc.value.message
