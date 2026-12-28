"""`bootstrap`'s Google Cloud part against an in-process Google."""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

from vecten.deploy.gcp import bootstrap
from vecten.deploy.gcp.api import Api
from vecten.deploy.gcp.bootstrap import (
    DEPLOY_CAPABILITIES,
    DEPLOY_ROLES,
    DNS_ROLE,
    POOL,
    PROVIDER,
    Target,
    prepare,
)
from vecten_shared.config import EnvironmentFacts
from vecten_shared.output import ExitCode, Failure

ROOT = Path(__file__).parents[3]
INVENTORY = ROOT / ".ai/openspec/changes/scope-aws-deploy-role/inventory.md"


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
ZONE = ("example-project", "example-com")
OPERATOR = "user:ana@example.com"
TARGET = Target(
    project="acme",
    env="prod",
    region="europe-west3",
    gcp_project="example-project",
    domain="data.example.com",
    dns_zone="example.com",
    dns_zone_project="example-project",
    branch="main",
    subject_prefixes=("repo:acme/data", "repo:acme@11/data@22"),
    components=("platform", "mcp"),
    profile="standard",
    operator=OPERATOR,
)
MINIMAL = dataclasses.replace(TARGET, profile="minimal")
MOVED = dataclasses.replace(TARGET, domain="new.example.com")


def email(account: str) -> str:
    return f"{account}@example-project.iam.gserviceaccount.com"


def member(account: str) -> str:
    return f"serviceAccount:{email(account)}"


@pytest.fixture
def cloud(monkeypatch):
    return fake.FakeCloud(zones={ZONE: "example.com."}).install(monkeypatch)


def run(cloud, target=TARGET, recorded=None):
    api = Api(target.gcp_project, sleep=cloud.sleep, clock=cloud.clock)
    done = prepare(api, target, recorded or {})
    # What `bootstrap` saves in vecten.toml, which takes plain identifiers only.
    EnvironmentFacts(cloud_ids=done.cloud_ids)
    return done


def refusal(cloud, target=TARGET) -> Failure:
    with pytest.raises(Failure) as caught:
        run(cloud, target)
    return caught.value


def bucket_of(cloud) -> str:
    return next(iter(cloud.buckets))


def deployed(cloud, *hosts: str, records: tuple[str, ...] = ()) -> None:
    """Terraform state with these hosts and `A` records."""
    resources: list[dict] = [
        {"module": f'module.environment.module.host["{h}"]', "type": "x", "instances": [{}]}
        for h in hosts
    ]
    for name in records:
        attributes = {"project": ZONE[0], "managed_zone": ZONE[1], "name": f"{name}."}
        resources.append(
            {"type": "google_dns_record_set", "instances": [{"attributes": attributes}]}
        )
    state = json.dumps({"resources": resources}).encode()
    cloud.objects[bucket_of(cloud), "prod/gcp/default.tfstate"] = state


def test_first_run_creates_everything(cloud):
    done = run(cloud)

    assert cloud.labels == {"vecten_project": "acme", "vecten_env": "prod"}
    assert set(bootstrap.APIS) <= cloud.apis
    state = cloud.buckets[done.state_bucket]
    assert state["versioning"] == {"enabled": True}
    assert state["iamConfiguration"] == {
        "uniformBucketLevelAccess": {"enabled": True},
        "publicAccessPrevention": "enforced",
    }
    assert state["labels"] == cloud.labels
    assert set(cloud.accounts) == {
        email(a)
        for a in (
            "vecten-deploy",
            "vecten-plan",
            "vecten-platform-host",
            "vecten-platform-run",
            "vecten-mcp-host",
            "vecten-mcp-run",
        )
    }
    assert not [c for c in cloud.calls if "/keys" in c[1]]
    assert done.report["rights_pending"] == []
    assert done.environment_variables == {
        "VECTEN_GCP_PROVIDER": f"projects/123456789012/locations/global"
        f"/workloadIdentityPools/{POOL}/providers/{PROVIDER}",
        "VECTEN_GCP_SERVICE_ACCOUNT": email("vecten-deploy"),
        "VECTEN_GCP_PROJECT": "example-project",
    }
    assert done.repository_variables["VECTEN_GCP_PLAN_SERVICE_ACCOUNT_PROD"] == email("vecten-plan")
    assert bootstrap.recorded_hosts(done.cloud_ids) == {"platform": ["platform"], "mcp": ["mcp"]}


def test_facts_tell_one_layout_from_another_and_name_the_zone(cloud):
    both = run(cloud, MINIMAL).cloud_ids
    one = run(cloud, dataclasses.replace(MINIMAL, components=("platform",)), both).cloud_ids
    assert bootstrap.recorded_hosts(both) == {"main": ["platform", "mcp"]}
    assert bootstrap.recorded_hosts(one) == {"main": ["platform"]}
    assert both["dns_zone"] == "example.com"


def test_the_longest_domain_is_recorded(cloud):
    labels = ".".join(["a" * 63, "b" * 63, "c" * 63])
    domain = f"{labels}.{'d' * 49}.example.com"
    assert len(domain) == 253
    done = run(cloud, dataclasses.replace(TARGET, domain=domain))
    assert bootstrap.recorded_places(done.cloud_ids)[0].domain == domain


def test_second_run_writes_nothing(cloud):
    first = run(cloud)
    before = len(cloud.writes)
    again = run(cloud, recorded=first.cloud_ids)
    assert cloud.writes[before:] == []
    assert again.cloud_ids == first.cloud_ids
    assert not (again.report["created"] or again.report["updated"])


@pytest.mark.parametrize("labels", [{"vecten_env": "staging"}, {"vecten_project": "other"}])
def test_project_labelled_for_another_environment_is_refused_before_any_write(cloud, labels):
    cloud.labels = labels
    error = refusal(cloud)
    assert error.code == ExitCode.REFUSED
    assert next(iter(labels.values())) in error.message
    assert cloud.writes == []


def test_project_whose_labels_cannot_be_read_is_left_alone(cloud):
    cloud.apis.remove("cloudresourcemanager")
    cloud.labels = {"vecten_env": "staging"}
    error = refusal(cloud)
    assert error.code == ExitCode.PREREQUISITE
    assert "gcloud services enable cloudresourcemanager.googleapis.com" in error.message
    assert cloud.writes == [] and "cloudresourcemanager" not in cloud.apis


def test_project_another_tfvars_names_is_refused_before_any_call(cloud):
    error = refusal(cloud, dataclasses.replace(TARGET, others={"staging": "example-project"}))
    assert error.code == ExitCode.REFUSED and "staging" in error.message
    assert cloud.calls == []


@pytest.mark.parametrize("name", ["", "elsewhere-project"])
def test_missing_project_exits_3(cloud, name):
    error = refusal(cloud, dataclasses.replace(TARGET, gcp_project=name))
    assert error.code == ExitCode.PREREQUISITE and "gcp_project" in error.message
    assert cloud.writes == []


def test_missing_zone_exits_3_and_creates_nothing(cloud):
    cloud.zones = {}
    error = refusal(cloud)
    assert error.code == ExitCode.PREREQUISITE
    named = error.details
    assert named == {"dns_zone": "example.com", "project": "example-project"}
    assert all(value in error.message for value in named.values())
    assert [path for _, path, _ in cloud.writes] == [
        "serviceusage/v1/projects/example-project/services:batchEnable"
    ]
    assert not (cloud.accounts or cloud.buckets or cloud.labels)


def test_zone_in_another_project_gets_the_role_there(cloud):
    cloud.zones = {("dns-project", "shared"): "example.com."}
    run(cloud, dataclasses.replace(TARGET, dns_zone_project="dns-project"))
    role = f"projects/dns-project/roles/{DNS_ROLE}"
    assert role in cloud.roles
    assert (role, member("vecten-deploy")) in cloud.grants("zone dns-project/shared")


def test_bucket_name_held_by_another_project_is_refused(cloud):
    run(cloud)
    cloud.buckets[bucket_of(cloud)]["projectNumber"] = "999"
    before = len(cloud.writes)
    assert refusal(cloud).code == ExitCode.REFUSED
    assert cloud.writes[before:] == []


def test_deploy_account_holds_only_the_table_and_acts_as_host_accounts_only(cloud):
    done = run(cloud)
    deploy = member("vecten-deploy")
    assert {r for r, m in cloud.grants() if m == deploy} == set(DEPLOY_ROLES)
    assert deploy not in {m for _, m in cloud.grants(f"bucket {done.state_bucket}")}
    acts_as = {
        key
        for key in cloud.policies
        if ("roles/iam.serviceAccountUser", deploy) in cloud.grants(key)
    }
    assert acts_as == {
        f"account {email('vecten-platform-host')}",
        f"account {email('vecten-mcp-host')}",
    }


def test_dns_condition_admits_a_records_at_and_under_the_domain(cloud):
    run(cloud)
    expression = cloud.conditions("zone example-project/example-com", member("vecten-deploy"))[
        f"projects/example-project/roles/{DNS_ROLE}"
    ]
    assert expression == (
        "resource.type != 'dns.googleapis.com/ResourceRecordSet' || "
        "resource.name.endsWith('/rrsets/data.example.com./A') || "
        "resource.name.endsWith('.data.example.com./A')"
    )


def test_plan_account_reads_the_environments_state_and_writes_only_its_lock(cloud):
    done = run(cloud)
    plan = member("vecten-plan")
    held = cloud.conditions(f"bucket {done.state_bucket}", plan)
    objects = f"projects/_/buckets/{done.state_bucket}/objects/"
    lock = f"resource.name == '{objects}prod/gcp/default.tflock'"
    assert held["roles/storage.objectUser"] == lock
    assert held["roles/storage.objectViewer"].startswith(
        f"resource.name.startsWith('{objects}prod/')"
    )
    project = {r for r, m in cloud.grants() if m == plan}
    assert project == set(bootstrap.PLAN_ROLES)
    assert not [r for r in project if "secretAccessor" in r or r.endswith("dmin")]


def test_only_the_setup_hosts_agent_reads_the_setup_secrets(cloud):
    run(cloud)
    readers = {
        host: cloud.conditions("project", member(host)).get("roles/secretmanager.secretAccessor")
        for host in (
            "vecten-platform-host",
            "vecten-platform-run",
            "vecten-mcp-host",
            "vecten-mcp-run",
        )
    }
    secrets = "projects/123456789012/secrets/vecten-acme-prod-"
    assert readers == {
        "vecten-platform-host": None,
        "vecten-platform-run": f"resource.name.startsWith('{secrets}platform-')",
        "vecten-mcp-host": f"resource.name.startsWith('{secrets}setup-')",
        "vecten-mcp-run": f"resource.name.startsWith('{secrets}mcp-')",
    }


def test_only_the_repository_and_its_environment_can_sign_in(cloud):
    done = run(cloud)
    provider = cloud.pools[done.environment_variables["VECTEN_GCP_PROVIDER"]]
    assert provider["attributeCondition"] == (
        "assertion.repository_owner_id == '11' && assertion.repository_id == '22'"
    )
    subjects = {
        m.partition("/subject/")[2] for _, m in cloud.grants(f"account {email('vecten-deploy')}")
    }
    assert subjects == {
        "repo:acme/data:environment:prod",
        "repo:acme@11/data@22:environment:prod",
    }
    planners = {
        m.partition("/subject/")[2] for _, m in cloud.grants(f"account {email('vecten-plan')}")
    }
    assert "repo:acme/data:pull_request" in planners
    assert "repo:acme/data:ref:refs/heads/main" in planners
    assert not [s for s in planners if ":environment:" in s]


def test_subject_google_would_refuse_is_named(cloud):
    with pytest.raises(Failure, match="127"):
        dataclasses.replace(TARGET, subject_prefixes=(f"repo:acme/{'x' * 100}",))


def test_retired_project_is_restored_for_a_new_repository_before_anyone_can_sign_in(cloud):
    done = run(cloud)
    provider = done.environment_variables["VECTEN_GCP_PROVIDER"]
    pool = provider.rpartition("/providers/")[0]
    cloud.pools[pool]["state"] = cloud.pools[provider]["state"] = "DELETED"
    cloud.roles[f"projects/example-project/roles/{DNS_ROLE}"]["deleted"] = True
    cloud.labels = {}
    cloud.calls.clear()

    other = dataclasses.replace(
        TARGET, project="beta", subject_prefixes=("repo:beta/data", "repo:beta@33/data@44")
    )
    again = run(cloud, other)

    assert "assertion.repository_id == '44'" in cloud.pools[provider]["attributeCondition"]
    assert again.report["restored"] == ["identity pool", "identity provider", f"role {DNS_ROLE}"]
    deploy = email("vecten-deploy")
    steps = [
        (path.rpartition("/")[2], body)
        for _, path, body in cloud.writes
        if POOL in path or path.endswith(f"{deploy}:setIamPolicy")
    ]
    names = [name for name, _ in steps]
    assert names[:4] == [f"{deploy}:setIamPolicy", f"{POOL}:undelete", "github:undelete", "github"]
    assert steps[0][1]["policy"]["bindings"] == []
    assert {m for _, m in cloud.grants(f"account {deploy}") if "acme" in m} == set()


@pytest.mark.parametrize("came_back", ["deleted provider", "deleted pool", "disabled pool"])
def test_a_failed_condition_write_leaves_nobody_trusted(cloud, came_back):
    done = run(cloud)
    provider = done.environment_variables["VECTEN_GCP_PROVIDER"]
    pool = provider.rpartition("/providers/")[0]
    if came_back == "disabled pool":
        cloud.pools[pool]["disabled"] = True
    else:
        cloud.pools[pool if "pool" in came_back else provider]["state"] = "DELETED"
    other = dataclasses.replace(TARGET, subject_prefixes=("repo:beta/data", "repo:beta@33/data@44"))
    cloud.fail["/providers/github"] = [fake.Refused(400, "INVALID_ARGUMENT")]
    cloud.fail_method = "PATCH"
    with pytest.raises(Failure):
        run(cloud, other, done.cloud_ids)
    assert "== '22'" in cloud.pools[provider]["attributeCondition"]
    for account in ("vecten-deploy", "vecten-plan"):
        assert cloud.grants(f"account {email(account)}") == set()

    run(cloud, other, done.cloud_ids)
    assert "== '44'" in cloud.pools[provider]["attributeCondition"]
    trusted = {m for _, m in cloud.grants(f"account {email('vecten-deploy')}")}
    assert trusted and not [m for m in trusted if "acme" in m]


def test_provider_that_admits_more_is_corrected(cloud):
    done = run(cloud)
    provider = cloud.pools[done.environment_variables["VECTEN_GCP_PROVIDER"]]
    provider["oidc"]["jwksJson"] = "{}"
    provider["attributeMapping"]["attribute.actor"] = "assertion.actor"
    run(cloud, recorded=done.cloud_ids)
    provider = cloud.pools[done.environment_variables["VECTEN_GCP_PROVIDER"]]
    assert provider["oidc"] == {"issuerUri": bootstrap.GITHUB_ISSUER}
    assert provider["attributeMapping"] == {"google.subject": "assertion.sub"}


def test_entry_of_a_deleted_account_goes_before_the_account_is_made(cloud):
    cloud.grant("project", "roles/owner", f"deleted:{member('vecten-deploy')}?uid=7")
    cloud.grant("project", "roles/owner", "user:ana@example.com")
    cloud.grant(
        "zone example-project/example-com",
        "roles/dns.admin",
        f"deleted:{member('vecten-deploy')}?uid=7",
    )
    run(cloud)
    owners = {m for r, m in cloud.grants() if r == "roles/owner"}
    assert owners == {"user:ana@example.com"}
    zone = {r for r, _ in cloud.grants("zone example-project/example-com")}
    assert "roles/dns.admin" not in zone


def test_removed_host_loses_its_bindings_then_its_accounts(cloud):
    done = run(cloud)
    deployed(cloud, "platform", "mcp")
    during = run(cloud, MINIMAL, done.cloud_ids)
    assert email("vecten-mcp-run") in cloud.accounts
    assert during.report["deleted"] == []

    deployed(cloud, "main")
    cloud.calls.clear()
    after = run(cloud, MINIMAL, during.cloud_ids)
    assert len(after.report["deleted"]) == 4
    assert {e.partition("@")[0] for e in cloud.accounts} == {
        "vecten-deploy",
        "vecten-plan",
        "vecten-main-host",
        "vecten-main-run",
    }
    left = [m for key in cloud.policies for _, m in cloud.grants(key)]
    assert not [m for m in left if "deleted:" in m or "vecten-mcp" in m]
    order = [f"{method} {path}" for method, path, _ in cloud.writes]
    unbound = next(i for i, o in enumerate(order) if o.endswith("example-project:setIamPolicy"))
    assert unbound < next(i for i, o in enumerate(order) if o.startswith("DELETE"))


@pytest.mark.parametrize(
    "content", [b'{"version": 4, "resources": [{"modu', b"", b"[]", b"{}", b'{"resources": null}']
)
def test_unreadable_state_deletes_nothing(cloud, content):
    done = run(cloud)
    cloud.objects[bucket_of(cloud), "prod/gcp/default.tfstate"] = content
    before, accounts, grants = len(cloud.writes), set(cloud.accounts), cloud.grants()
    with pytest.raises(Failure):
        run(cloud, MINIMAL, done.cloud_ids)
    assert cloud.writes[before:] == []
    assert (set(cloud.accounts), cloud.grants()) == (accounts, grants)


def test_moved_domain_keeps_the_old_one_until_the_state_is_clear_of_it(cloud):
    first = run(cloud)
    deployed(cloud, "platform", records=("airflow.data.example.com",))
    second = run(cloud, MOVED, first.cloud_ids)
    zone, role = "zone example-project/example-com", f"projects/example-project/roles/{DNS_ROLE}"
    both = cloud.conditions(zone, member("vecten-deploy"))[role]
    assert "'.data.example.com./A'" in both and "'.new.example.com./A'" in both

    deployed(cloud, "platform", records=("airflow.new.example.com",))
    run(cloud, MOVED, second.cloud_ids)
    after = cloud.conditions(zone, member("vecten-deploy"))[role]
    assert "data.example.com" not in after and "'.new.example.com./A'" in after


def test_move_to_a_subdomain_drops_the_parent_once_only_its_own_records_remain(cloud):
    first = run(cloud)
    below = dataclasses.replace(TARGET, domain="new.data.example.com")
    zone, role = "zone example-project/example-com", f"projects/example-project/roles/{DNS_ROLE}"
    new = "airflow.new.data.example.com"
    deployed(cloud, "platform", records=("airflow.data.example.com", new))
    second = run(cloud, below, first.cloud_ids)
    assert "'.data.example.com./A'" in cloud.conditions(zone, member("vecten-deploy"))[role]

    deployed(cloud, "platform", records=(new,))
    run(cloud, below, second.cloud_ids)
    after = cloud.conditions(zone, member("vecten-deploy"))[role]
    assert "'.data.example.com./A'" not in after and "'.new.data.example.com./A'" in after


def test_moved_zone_loses_the_roles_once_clear_and_a_vanished_one_is_skipped(cloud):
    first = run(cloud)
    cloud.zones["example-project", "example-org"] = "example.org."
    moved = dataclasses.replace(TARGET, domain="data.example.org", dns_zone="example.org")
    run(cloud, moved, first.cloud_ids)
    assert cloud.grants("zone example-project/example-com") == set()
    assert cloud.grants("zone example-project/example-org")
    del cloud.zones[ZONE]
    run(cloud, moved, first.cloud_ids)


def test_second_operator_keeps_the_first(cloud):
    done = run(cloud)
    cloud.fail["default.tfstate"] = [fake.Refused(403, "PERMISSION_DENIED")] * 2
    run(cloud, dataclasses.replace(TARGET, operator="user:ben@example.com"), done.cloud_ids)
    admins = {m for r, m in cloud.grants() if r == "roles/secretmanager.admin"}
    assert {OPERATOR, "user:ben@example.com"} <= admins


def test_policy_written_by_someone_else_in_between_is_read_again(cloud):
    cloud.fail["example-project:setIamPolicy"] = [
        fake.Refused(409, "ABORTED"),
        fake.Refused(400, "INVALID_ARGUMENT"),
    ]
    run(cloud)
    assert ("roles/compute.admin", member("vecten-deploy")) in cloud.grants()


def test_rights_are_asked_as_the_deploy_account_and_the_operators_loan_ends(cloud):
    asked = [fake.Refused(403, "PERMISSION_DENIED")] * 2
    cloud.fail["vecten-deploy@example-project.iam.gserviceaccount.com:generateAccessToken"] = asked
    run(cloud)
    signers = {auth for path, auth in cloud.signed if path.endswith(":testIamPermissions")}
    assert signers == {f"Bearer {fake.DEPLOY_TOKEN}"}
    assert not [m for _, m in cloud.grants(f"account {email('vecten-deploy')}") if m == OPERATOR]


def test_rights_that_never_answer_are_named_and_the_loan_still_ends(cloud):
    cloud.never_minted = True
    done = run(cloud)
    assert done.report["rights_pending"] == ["iam.serviceAccounts.getAccessToken"]
    assert not [m for _, m in cloud.grants(f"account {email('vecten-deploy')}") if m == OPERATOR]


def test_error_names_the_status_and_never_googles_message(cloud):
    cloud.fail["/b"] = [fake.Refused(400, "INVALID_ARGUMENT")]
    message = refusal(cloud).message
    assert "INVALID_ARGUMENT" in message and "quotes" not in message


def test_capabilities_match_the_aws_inventory():
    text = INVENTORY.read_text().partition("## Candidate deploy-role grants")[2]
    rows = re.findall(r"^\| ([^|]+?) \| ", text.partition("\n## ")[0], re.MULTILINE)
    services = [r for r in rows if r not in ("Service and call site", "---")]
    assert services and set(services) == set(DEPLOY_CAPABILITIES)


# From Google's published definitions of the roles.
CANNOT = {
    "roles/cloudsql.admin",
    "roles/compute.admin",
    "roles/secretmanager.admin",
    "roles/servicenetworking.networksAdmin",
    "roles/storage.admin",
}


def test_no_deploy_role_can_change_a_policy_of_the_project_or_an_account():
    # A new role joins the set once its permissions were read for the forbidden rights:
    # setting those policies, making accounts or keys, changing roles, enabling APIs.
    assert set(DEPLOY_ROLES) <= CANNOT
    assert {r for c in DEPLOY_CAPABILITIES.values() for r in c.accounts} == {
        "roles/iam.serviceAccountUser"
    }
    assert not [p for p in bootstrap.DNS_ROLE_PERMISSIONS if "IamPolicy" in p]
