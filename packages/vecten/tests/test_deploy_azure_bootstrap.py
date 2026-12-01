import importlib.util
import sys
from pathlib import Path

import pytest

from vecten.deploy.azure import bootstrap
from vecten.deploy.azure.arm import Arm
from vecten.deploy.names import (
    azure_account_name,
    azure_group_names,
    azure_vault_prefix,
    azure_writer_role_id,
)
from vecten_shared.output import ExitCode, Failure


def _fake_module():
    # Every package's test directory is a package named `tests`, so a relative import
    # resolves against whichever one pytest imported first; load the helper by path.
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
S = f"/subscriptions/{SUB}"
PREFIXES = ("repo:acme/data", "repo:acme@101/data@202")
TARGET = bootstrap.Target(
    project="acme",
    env="prod",
    region="germanywestcentral",
    subscription=SUB,
    tenant="00000000-0000-0000-0000-00000000000b",
    dns_zone="acme.example",
    branch="main",
    subject_prefixes=PREFIXES,
    operator_id="operator-oid",
    operator_type="User",
)
ENV_GROUP_NAME, STATE_GROUP_NAME = azure_group_names(SUB, "acme", "prod")
ENV_GROUP = f"{S}/resourceGroups/{ENV_GROUP_NAME}"
STATE_GROUP = f"{S}/resourceGroups/{STATE_GROUP_NAME}"
STATE_ACCOUNT = azure_account_name(SUB, "acme", "prod", "state")
BACKUPS_ACCOUNT = azure_account_name(SUB, "acme", "prod", "backups")
VAULTS = azure_vault_prefix(SUB, "acme", "prod")
TFSTATE = (
    f"{STATE_GROUP}/providers/Microsoft.Storage/storageAccounts/{STATE_ACCOUNT}"
    "/blobServices/default/containers/tfstate"
)


@pytest.fixture
def arm(monkeypatch):
    fake = fakes.FakeArm().install(monkeypatch)
    fake.add(f"{S}/resourceGroups/dns/providers/Microsoft.Network/dnszones/acme.example")
    for namespace in bootstrap.PROVIDERS:
        fake.add(f"{S}/providers/{namespace}", {"registrationState": "Registered"})
    return fake


def run():
    return bootstrap.prepare(Arm(sleep=lambda seconds: None), TARGET)


def assignments(arm) -> list[dict]:
    return [
        doc["properties"] | {"scope": doc["id"].split("/providers/Microsoft.Authorization/")[0]}
        for key, doc in arm.resources.items()
        if "/microsoft.authorization/roleassignments/" in key
    ]


def role(guid: str) -> str:
    return f"{S}/providers/Microsoft.Authorization/roleDefinitions/{guid}"


def test_missing_dns_zone_exits_3_and_creates_nothing(arm):
    arm.resources.pop(
        f"{S}/resourceGroups/dns/providers/Microsoft.Network/dnszones/acme.example".lower()
    )
    with pytest.raises(Failure) as exc:
        run()
    assert exc.value.code == ExitCode.PREREQUISITE
    assert "acme.example" in exc.value.message
    assert arm.writes("PUT") == [] and arm.writes("POST") == []


def test_first_bootstrap_creates_the_groups_accounts_vaults_and_identities(arm):
    run()
    tags = {"vecten:project": "acme", "vecten:env": "prod"}
    for path in (
        ENV_GROUP,
        STATE_GROUP,
        f"{STATE_GROUP}/providers/Microsoft.Storage/storageAccounts/{STATE_ACCOUNT}",
        f"{STATE_GROUP}/providers/Microsoft.Storage/storageAccounts/{BACKUPS_ACCOUNT}",
        *(
            f"{ENV_GROUP}/providers/Microsoft.KeyVault/vaults/{VAULTS}-{s}"
            for s in ("platform", "mcp", "deploy", "admin", "setup")
        ),
        f"{STATE_GROUP}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/vecten-acme-prod-deploy",
        f"{STATE_GROUP}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/vecten-acme-prod-plan",
    ):
        found = arm.get(path)
        assert found is not None, path
        role_tag = {ENV_GROUP: "environment", STATE_GROUP: "state"}.get(path)
        assert found["tags"] == tags | ({"vecten:role": role_tag} if role_tag else {}), path
    assert arm.get(TFSTATE) is not None
    state = arm.get(f"{STATE_GROUP}/providers/Microsoft.Storage/storageAccounts/{STATE_ACCOUNT}")
    assert state["properties"]["allowSharedKeyAccess"] is False
    vault = arm.get(f"{ENV_GROUP}/providers/Microsoft.KeyVault/vaults/{VAULTS}-platform")
    assert vault["properties"]["enableRbacAuthorization"] is True
    assert vault["properties"]["softDeleteRetentionInDays"] == 7
    assert "enablePurgeProtection" not in vault["properties"]


def test_backups_keep_deleted_blobs_and_containers(arm):
    run()
    service = arm.get(
        f"{STATE_GROUP}/providers/Microsoft.Storage/storageAccounts/{BACKUPS_ACCOUNT}"
        "/blobServices/default"
    )["properties"]
    assert service["isVersioningEnabled"] is True
    assert service["deleteRetentionPolicy"] == {"enabled": True, "days": 7}
    assert service["containerDeleteRetentionPolicy"] == {"enabled": True, "days": 7}


def test_bootstrap_twice_changes_nothing(arm):
    first = run()
    before = len(arm.calls)
    second = run()
    writes = [
        p
        for m, p, _ in arm.calls[before:]
        if m == "PUT" or (m == "POST" and not p.endswith("/checkNameAvailability"))
    ]
    assert writes == []
    assert second.cloud_ids == first.cloud_ids
    assert second.report["created"] == [] and second.report["updated"] == []


def test_soft_deleted_vault_is_recovered(arm):
    name = f"{VAULTS}-mcp"
    arm.add(
        f"{S}/providers/Microsoft.KeyVault/locations/germanywestcentral/deletedVaults/{name}",
        {"properties": {"vaultId": "x"}},
    )
    result = run()
    puts = [b for m, p, b in arm.calls if m == "PUT" and p.endswith(f"/vaults/{name}")]
    assert puts[0]["properties"]["createMode"] == "recover"
    assert f"vault {name}" in result.report["recovered"]


def test_federated_credentials_cover_both_subject_forms(arm):
    run()
    subjects = {
        doc["properties"]["subject"]
        for key, doc in arm.resources.items()
        if "/federatedidentitycredentials/" in key
    }
    assert subjects == {
        "repo:acme/data:environment:prod",
        "repo:acme@101/data@202:environment:prod",
        "repo:acme/data:pull_request",
        "repo:acme@101/data@202:pull_request",
        "repo:acme/data:ref:refs/heads/main",
        "repo:acme@101/data@202:ref:refs/heads/main",
    }
    deploy = [
        doc["properties"]["subject"]
        for key, doc in arm.resources.items()
        if "/vecten-acme-prod-deploy/federatedidentitycredentials/" in key
    ]
    assert all(s.endswith(":environment:prod") for s in deploy)


def test_writer_role_holds_blob_data_actions_only(arm):
    run()
    definition = arm.get(role(azure_writer_role_id(SUB)))["properties"]
    (permissions,) = definition["permissions"]
    assert permissions["actions"] == [
        "Microsoft.Storage/storageAccounts/blobServices/containers/read"
    ]
    assert all("/containers/blobs/" in a for a in permissions["dataActions"])
    assert definition["assignableScopes"] == [S]


def test_deploy_condition_names_the_four_roles_and_service_principals(arm):
    run()
    (boundary,) = [
        a for a in assignments(arm) if a["roleDefinitionId"] == role(bootstrap.RBAC_ADMINISTRATOR)
    ]
    assert boundary["scope"] == ENV_GROUP and boundary["conditionVersion"] == "2.0"
    condition = boundary["condition"]
    for guid in (
        bootstrap.SECRETS_USER,
        bootstrap.SECRETS_OFFICER,
        bootstrap.BLOB_READER,
        azure_writer_role_id(SUB),
    ):
        assert condition.count(guid) == 2
    assert bootstrap.BLOB_CONTRIBUTOR not in condition
    assert condition.count("{'ServicePrincipal'}") == 2


def test_plan_reads_the_group_and_leases_only_its_environment_state(arm):
    run()
    plan = [a for a in assignments(arm) if a["principalId"] == "principal-vecten-acme-prod-plan"]
    assert {(a["scope"], a["roleDefinitionId"]) for a in plan} == {
        (ENV_GROUP, role(bootstrap.READER)),
        (TFSTATE, role(azure_writer_role_id(SUB))),
    }
    (lease,) = [a for a in plan if a["scope"] == TFSTATE]
    # The plan identity writes no other blob, such as the stored outputs beside the state.
    assert (
        "@Resource[Microsoft.Storage/storageAccounts/blobServices/containers/blobs:path]"
        " StringEquals 'prod/azure.tfstate'" in lease["condition"]
    )
    assert "StringEquals 'prod/snowflake.tfstate'" in lease["condition"]
    assert ":path] StringStartsWith" not in lease["condition"]
    assert ":prefix] StringStartsWith 'prod/'" in lease["condition"]
    assert (
        "@Request[Microsoft.Storage/storageAccounts/blobServices/containers/blobs:prefix]"
        in lease["condition"]
    )


def test_operator_gets_the_data_roles(arm):
    run()
    operator = {
        (a["scope"].rsplit("/", 1)[-1], a["roleDefinitionId"].rsplit("/", 1)[-1])
        for a in assignments(arm)
        if a["principalId"] == "operator-oid"
    }
    assert operator == {
        *(
            (f"{VAULTS}-{s}", bootstrap.SECRETS_OFFICER)
            for s in ("platform", "mcp", "deploy", "admin", "setup")
        ),
        ("tfstate", bootstrap.BLOB_CONTRIBUTOR),
        (ENV_GROUP_NAME, bootstrap.BLOB_CONTRIBUTOR),
        (BACKUPS_ACCOUNT, bootstrap.BLOB_CONTRIBUTOR),
        (BACKUPS_ACCOUNT, bootstrap.BLOB_DELEGATOR),
    }
    assert all(
        a["principalType"] == "User" for a in assignments(arm) if a["principalId"] == "operator-oid"
    )


def test_no_identity_holds_a_role_on_the_backups_account_but_the_operator(arm):
    run()
    on_backups = {a["principalId"] for a in assignments(arm) if BACKUPS_ACCOUNT in a["scope"]}
    assert on_backups == {"operator-oid"}


def test_github_variables_hold_no_secret(arm):
    result = run()
    # The deploy job declares the environment and reads its variables; the plan job declares
    # none, so its variables are repository-wide and named per environment, as on AWS.
    assert result.environment_variables == {
        "VECTEN_AZURE_CLIENT_ID": "client-vecten-acme-prod-deploy",
        "VECTEN_AZURE_TENANT_ID": TARGET.tenant,
        "VECTEN_AZURE_SUBSCRIPTION_ID": SUB,
    }
    assert result.repository_variables == {
        "VECTEN_AZURE_PLAN_CLIENT_ID_PROD": "client-vecten-acme-prod-plan",
        "VECTEN_AZURE_TENANT_ID_PROD": TARGET.tenant,
        "VECTEN_AZURE_SUBSCRIPTION_ID_PROD": SUB,
    }


def test_cloud_ids_record_the_names_terraform_takes(arm):
    result = run()
    assert result.state_bucket == STATE_ACCOUNT
    assert result.cloud_ids == {
        "subscription": SUB,
        "tenant": TARGET.tenant,
        "resource_group": ENV_GROUP_NAME,
        "state_group": STATE_GROUP_NAME,
        "state_account": STATE_ACCOUNT,
        "backups_account": BACKUPS_ACCOUNT,
        "env_account": azure_account_name(SUB, "acme", "prod", "env"),
        "vault_prefix": VAULTS,
        "dns_zone_group": "dns",
        "writer_role": azure_writer_role_id(SUB),
        "deploy_client": "client-vecten-acme-prod-deploy",
        "plan_client": "client-vecten-acme-prod-plan",
    }


def test_an_unregistered_provider_is_registered(arm):
    key = f"{S}/providers/Microsoft.Compute".lower()
    arm.resources[key]["registrationState"] = "NotRegistered"
    calls_before = len(arm.calls)

    # Azure registers in the background; the next read after the wait finds it done.
    def flip(*args):
        arm.resources[key]["registrationState"] = "Registered"

    bootstrap.prepare(Arm(sleep=flip), TARGET)
    posts = [p for m, p, _ in arm.calls[calls_before:] if p.endswith("/register")]
    assert posts == [f"{S}/providers/Microsoft.Compute/register"]


def test_operator_principal_comes_from_the_token(arm):
    arm.credential.claims = {"oid": "sp-oid", "idtyp": "app"}
    assert bootstrap.operator_principal() == ("sp-oid", "ServicePrincipal")
    arm.credential.claims = {"oid": "user-oid", "scp": "user_impersonation"}
    assert bootstrap.operator_principal() == ("user-oid", "User")


def test_deploy_holds_exactly_the_roles_the_design_lists(arm):
    run()
    deploy = {
        (a["scope"], a["roleDefinitionId"].rsplit("/", 1)[-1])
        for a in assignments(arm)
        if a["principalId"] == "principal-vecten-acme-prod-deploy"
    }
    zone = f"{S}/resourceGroups/dns/providers/Microsoft.Network/dnszones/acme.example"
    assert deploy == {
        (ENV_GROUP, bootstrap.CONTRIBUTOR),
        (ENV_GROUP, bootstrap.RBAC_ADMINISTRATOR),
        (ENV_GROUP, bootstrap.BLOB_CONTRIBUTOR),
        (TFSTATE, azure_writer_role_id(SUB)),
        (zone, bootstrap.DNS_ZONE_CONTRIBUTOR),
        *(
            (
                f"{ENV_GROUP}/providers/Microsoft.KeyVault/vaults/{VAULTS}-{s}",
                bootstrap.SECRETS_OFFICER,
            )
            for s in ("platform", "mcp", "deploy", "admin", "setup")
        ),
    }
    assert all(
        a["principalType"] == "ServicePrincipal"
        for a in assignments(arm)
        if a["principalId"] != "operator-oid"
    )


def test_no_ci_identity_can_delete_the_state_container(arm):
    # Storage Blob Data Contributor also carries deleting the container, which no condition
    # limits; the writer role carries blob data actions only.
    run()
    on_state = {
        (a["principalId"], a["roleDefinitionId"].rsplit("/", 1)[-1])
        for a in assignments(arm)
        if a["scope"] == TFSTATE and a["principalId"] != "operator-oid"
    }
    assert on_state == {
        ("principal-vecten-acme-prod-deploy", azure_writer_role_id(SUB)),
        ("principal-vecten-acme-prod-plan", azure_writer_role_id(SUB)),
    }


def test_state_account_keeps_deleted_containers(arm):
    run()
    service = arm.get(
        f"{STATE_GROUP}/providers/Microsoft.Storage/storageAccounts/{STATE_ACCOUNT}"
        "/blobServices/default"
    )["properties"]
    assert service["isVersioningEnabled"] is True
    assert service["containerDeleteRetentionPolicy"] == {"enabled": True, "days": 7}


def test_vaults_send_an_empty_access_policy_list(arm):
    run()
    vault = arm.get(f"{ENV_GROUP}/providers/Microsoft.KeyVault/vaults/{VAULTS}-platform")
    assert vault["properties"]["accessPolicies"] == []


def test_an_unconditioned_boundary_made_by_hand_is_refused(arm, monkeypatch):
    original = arm._put

    def exists(request, path, key, body):
        properties = (body or {}).get("properties", {})
        if properties.get("roleDefinitionId") == role(bootstrap.RBAC_ADMINISTRATOR):
            return fakes._response(request, 409, {"error": {"code": "RoleAssignmentExists"}})
        return original(request, path, key, body)

    monkeypatch.setattr(arm, "_put", exists)
    with pytest.raises(Failure) as exc:
        run()
    assert exc.value.code == ExitCode.REFUSED
    assert "Role Based Access Control Administrator" in exc.value.message
    assert "vecten-acme-prod" in exc.value.message


@pytest.mark.parametrize("taken", [STATE_ACCOUNT, f"{VAULTS}-admin"])
def test_a_name_held_elsewhere_is_refused_before_any_write(arm, taken):
    arm.taken.add(taken)
    with pytest.raises(Failure) as exc:
        run()
    assert exc.value.code == ExitCode.REFUSED and taken in exc.value.message
    writes = [p for m, p, _ in arm.calls if m == "PUT" or p.endswith("/register")]
    assert writes == []


def test_names_bootstrap_already_holds_are_not_refused(arm):
    run()
    # Azure reports a name as unavailable to its own holder as well.
    arm.taken.update({STATE_ACCOUNT, f"{VAULTS}-admin"})
    run()


def test_a_login_that_cannot_get_a_token_exits_3(arm, monkeypatch):
    from azure.core.exceptions import ClientAuthenticationError

    def refuse(*scopes, **kwargs):
        raise ClientAuthenticationError("refresh token expired for s3cr3t")

    monkeypatch.setattr(arm.credential, "get_token", refuse)
    with pytest.raises(Failure) as exc:
        bootstrap.operator_principal()
    assert exc.value.code == ExitCode.PREREQUISITE
    assert "az login" in exc.value.message and "s3cr3t" not in exc.value.message


def test_a_token_without_delegated_scopes_is_an_app(arm):
    arm.credential.claims = {"oid": "sp-oid"}
    assert bootstrap.operator_principal() == ("sp-oid", "ServicePrincipal")
    arm.credential.claims = {"oid": "user-oid", "scp": "user_impersonation"}
    assert bootstrap.operator_principal() == ("user-oid", "User")


def test_covers_matches_list_elements_by_content():
    desired = [{"actions": ["a"], "dataActions": ["x", "y"]}]
    returned = [{"dataActions": ["y", "x"], "actions": ["a"], "extra": None}]
    assert bootstrap._covers(returned, desired)
    assert not bootstrap._covers([{"actions": ["a"], "dataActions": ["x"]}], desired)
    assert not bootstrap._covers(returned + returned, desired)


def test_cloud_ids_are_facts_vecten_toml_accepts(arm):
    from vecten_shared.config import VectenConfig

    result = run()
    raw = {
        "users": 3,
        "project": {"name": "acme", "scaffold_version": "0.1.0"},
        "environments": {"prod": {"cloud_ids": result.cloud_ids}},
    }
    VectenConfig.model_validate(raw)


# Names alone collide: project `acme-prod` with environment `state` names its environment group
# exactly as project `acme` names the state group of `prod`.


def test_a_group_another_environment_holds_is_refused_before_any_write(arm):
    foreign = {"vecten:project": "acme-prod", "vecten:env": "state", "vecten:role": "environment"}
    arm.add(STATE_GROUP, {"location": "germanywestcentral", "tags": foreign})
    with pytest.raises(Failure) as exc:
        run()
    assert exc.value.code == ExitCode.REFUSED
    assert STATE_GROUP_NAME in exc.value.message and "acme-prod" in exc.value.message
    assert arm.get(STATE_GROUP)["tags"] == foreign
    assert [c for c in arm.calls if c[0] != "GET"] == []


def test_a_group_vecten_did_not_make_is_refused(arm):
    arm.add(ENV_GROUP, {"location": "germanywestcentral", "tags": {"owner": "finance"}})
    with pytest.raises(Failure) as exc:
        run()
    assert exc.value.code == ExitCode.REFUSED and ENV_GROUP_NAME in exc.value.message
    assert [c for c in arm.calls if c[0] != "GET"] == []


def test_the_state_group_is_not_taken_for_the_environment_group(arm):
    run()
    # The same project and environment, with the roles swapped, is still another group.
    arm.get(ENV_GROUP)["tags"]["vecten:role"] = "state"
    with pytest.raises(Failure) as exc:
        run()
    assert exc.value.code == ExitCode.REFUSED


def test_a_group_an_earlier_bootstrap_made_gains_its_role(arm):
    own = {"vecten:project": "acme", "vecten:env": "prod"}
    arm.add(ENV_GROUP, {"location": "germanywestcentral", "tags": dict(own)})
    run()
    assert arm.get(ENV_GROUP)["tags"] == own | {"vecten:role": "environment"}


def test_group_names_cannot_collide_across_projects_or_kinds():
    # Both read `vecten-acme-prod-state` as a bare prefix.
    first = azure_group_names(SUB, "acme-prod", "state")
    second = azure_group_names(SUB, "acme", "prod")
    assert len({*first, *second}) == 4
    assert first[0].startswith("vecten-acme-prod-state-") and second[1].endswith("-state")


def test_a_group_made_between_the_check_and_the_write_is_refused(arm, monkeypatch):
    foreign = {"vecten:project": "other", "vecten:env": "prod", "vecten:role": "environment"}
    register = bootstrap._Bootstrap.register_providers

    def another_run_makes_the_group(self):
        register(self)
        arm.add(ENV_GROUP, {"location": "germanywestcentral", "tags": dict(foreign)})

    monkeypatch.setattr(bootstrap._Bootstrap, "register_providers", another_run_makes_the_group)
    with pytest.raises(Failure) as exc:
        run()
    assert exc.value.code == ExitCode.REFUSED and ENV_GROUP_NAME in exc.value.message
    assert arm.get(ENV_GROUP)["tags"] == foreign
    assert not [
        path
        for method, path, _ in arm.calls
        if method == "PUT" and path.lower() == ENV_GROUP.lower()
    ]


def test_a_group_the_same_environment_makes_after_the_last_read_keeps_the_same_tags(arm):
    # Azure has no conditional create for a group, so the last instant before the PUT is
    # open; the name is this environment's own, and a second bootstrap of it writes these tags.
    original = arm._put

    def concurrent_bootstrap_first(request, path, key, body):
        if key == ENV_GROUP.lower() and key not in arm.resources:
            arm.add(ENV_GROUP, {"location": "germanywestcentral", "tags": dict(body["tags"])})
        return original(request, path, key, body)

    arm._put = concurrent_bootstrap_first
    run()
    assert arm.get(ENV_GROUP)["tags"] == {
        "vecten:project": "acme",
        "vecten:env": "prod",
        "vecten:role": "environment",
    }
