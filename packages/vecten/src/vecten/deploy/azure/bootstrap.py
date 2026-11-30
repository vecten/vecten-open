"""What `bootstrap` creates in an Azure subscription with the human's `az` login, who needs
Owner on it: the environment's and the state's resource groups, the state and backups storage
accounts, one Key Vault per secret scope, the blob writer role, the `deploy` and `plan`
identities with their GitHub federated credentials, and every role assignment the design
lists. Every step reads before it writes, so a rerun changes nothing that is already right.

Owner grants no data access on Azure, so the human running bootstrap also gets the data roles
an operator needs. The deploy identity holds Role Based Access Control Administrator on the
environment's group only under a condition: four data roles, to service principals. That
condition cannot name the hosts' identities, which Terraform creates later.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from vecten.deploy.azure.arm import Arm, ArmError
from vecten.deploy.names import (
    azure_account_name,
    azure_group_names,
    azure_role_assignment_name,
    azure_vault_prefix,
    azure_writer_role_id,
    name_prefix,
)
from vecten.deploy.terraform import state_key
from vecten_shared import azure_clients
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import SCOPES

GROUPS_API = "2024-03-01"
STORAGE_API = "2023-05-01"
VAULT_API = "2023-07-01"
IDENTITY_API = "2023-01-31"
AUTHORIZATION_API = "2022-04-01"
DNS_API = "2018-05-01"
PROVIDERS = (
    "Microsoft.Storage",
    "Microsoft.KeyVault",
    "Microsoft.Network",
    "Microsoft.Compute",
    "Microsoft.DBforPostgreSQL",
    "Microsoft.ManagedIdentity",
)
REGISTER_POLLS = 60

# Built-in role definition IDs, the same in every tenant.
CONTRIBUTOR = "b24988ac-6180-42a0-ab88-20f7382dd24c"
READER = "acdd72a7-3385-48ef-bd42-f606fba81ae7"
RBAC_ADMINISTRATOR = "f58310d9-a9f6-439a-9e8d-f62e7b41a168"
SECRETS_USER = "4633458b-17de-408a-b874-0445c86b69e6"
SECRETS_OFFICER = "b86a8fe4-44ce-4948-aee5-eccb2c155cd7"
BLOB_READER = "2a2b9908-6ea1-4ae2-8e65-a410df84e7d1"
BLOB_CONTRIBUTOR = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"
BLOB_DELEGATOR = "db58b8e5-c6ad-4a2a-8342-4190687cbf4a"
DNS_ZONE_CONTRIBUTOR = "befefa01-2a29-4197-83a8-272ff33ce314"
ROLE_NAMES = {
    CONTRIBUTOR: "Contributor",
    READER: "Reader",
    RBAC_ADMINISTRATOR: "Role Based Access Control Administrator",
    SECRETS_USER: "Key Vault Secrets User",
    SECRETS_OFFICER: "Key Vault Secrets Officer",
    BLOB_READER: "Storage Blob Data Reader",
    BLOB_CONTRIBUTOR: "Storage Blob Data Contributor",
    BLOB_DELEGATOR: "Storage Blob Delegator",
    DNS_ZONE_CONTRIBUTOR: "DNS Zone Contributor",
}

BLOB = "Microsoft.Storage/storageAccounts/blobServices/containers/blobs"
WRITER_DATA_ACTIONS = [f"{BLOB}/{action}" for action in ("read", "write", "delete")] + [
    f"{BLOB}/add/action",
    f"{BLOB}/move/action",
]
WRITER_ACTIONS = ["Microsoft.Storage/storageAccounts/blobServices/containers/read"]
STATE_CONTAINER = "tfstate"
# Which of an environment's two groups a group is, since their names alone can collide.
ROLE_TAG = "vecten:role"
BACKUPS_CONTAINER = "backups"
GITHUB_ISSUER = "https://token.actions.githubusercontent.com"
GITHUB_AUDIENCE = "api://AzureADTokenExchange"
SOFT_DELETE_DAYS = 7


@dataclass(frozen=True)
class Target:
    """One environment as bootstrap sees it."""

    project: str
    env: str
    region: str
    subscription: str
    tenant: str
    dns_zone: str
    branch: str
    subject_prefixes: tuple[str, ...]
    operator_id: str
    operator_type: str


@dataclass
class Ledger:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    recovered: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Prepared:
    state_bucket: str
    cloud_ids: dict[str, str]
    environment_variables: dict[str, str]
    repository_variables: dict[str, str]
    report: dict[str, Any]


# What each job sets as AZURE_CLIENT_ID, AZURE_TENANT_ID and AZURE_SUBSCRIPTION_ID: the apply
# and ship jobs declare the environment and read its variables; the plan job declares none, so
# it reads repository variables, one set per environment so a second bootstrap leaves the
# first's alone.
DEPLOY_VARIABLES = (
    "VECTEN_AZURE_CLIENT_ID",
    "VECTEN_AZURE_TENANT_ID",
    "VECTEN_AZURE_SUBSCRIPTION_ID",
)


def plan_variable_names(env: str) -> tuple[str, str, str]:
    suffix = env.upper().replace("-", "_")
    return (
        f"VECTEN_AZURE_PLAN_CLIENT_ID_{suffix}",
        f"VECTEN_AZURE_TENANT_ID_{suffix}",
        f"VECTEN_AZURE_SUBSCRIPTION_ID_{suffix}",
    )


def _github_variables(
    names: tuple[str, str, str], client: str, tenant: str, subscription: str
) -> dict[str, str]:
    return dict(zip(names, (client, tenant, subscription), strict=True))


LOGIN_HINT = "not signed in to Azure; run `az login`, then `az account set --subscription <id>`"


def token_claims() -> dict[str, Any]:
    """The claims of an ARM token for the login bootstrap runs with; no Graph call needed."""
    from azure.core.exceptions import AzureError

    try:
        token = azure_clients.credential().get_token("https://management.azure.com/.default")
    except AzureError:
        raise Failure(ExitCode.PREREQUISITE, LOGIN_HINT) from None
    token = token.token
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except IndexError, ValueError:
        raise Failure(ExitCode.PREREQUISITE, "the Azure login's token names no principal") from None


def operator_principal() -> tuple[str, str]:
    """The object ID and principal type of the login, from its token's claims.

    `idtyp` is an optional claim; without it, a token that carries no delegated scopes (`scp`)
    was issued to an application.
    """
    claims = token_claims()
    oid = claims.get("oid")
    if not isinstance(oid, str) or not oid:
        raise Failure(ExitCode.PREREQUISITE, "the Azure login's token names no principal")
    kind = claims.get("idtyp")
    app = kind == "app" if kind else "scp" not in claims
    return oid, "ServicePrincipal" if app else "User"


def _covers(existing: Any, desired: Any) -> bool:
    """Whether every value `desired` names is already so in `existing`."""
    if isinstance(desired, dict):
        return isinstance(existing, dict) and all(
            _covers(existing.get(k), v) for k, v in desired.items()
        )
    if isinstance(desired, list):
        if not isinstance(existing, list) or len(existing) != len(desired):
            return False
        # Azure may return a list's entries, and their keys, in another order.
        left = list(existing)
        for wanted in desired:
            match = next((i for i, item in enumerate(left) if _covers(item, wanted)), None)
            if match is None:
                return False
            left.pop(match)
        return True
    if isinstance(desired, str) and isinstance(existing, str):
        return desired.lower() == existing.lower()
    return existing == desired


class _Bootstrap:
    def __init__(self, arm: Arm, target: Target):
        self.arm = arm
        self.t = target
        self.ledger = Ledger()
        self.sub = f"/subscriptions/{target.subscription}"
        self.tags = {"vecten:project": target.project, "vecten:env": target.env}

    # --- generic -----------------------------------------------------------------------------

    def ensure(self, path: str, api: str, body: dict, label: str) -> dict:
        existing = self.arm.get(path, api)
        if existing is not None and _covers(existing, body):
            return existing
        done = self.arm.put(path, api, body)
        (self.ledger.updated if existing is not None else self.ledger.created).append(label)
        return done

    def role_id(self, guid: str) -> str:
        return f"{self.sub}/providers/Microsoft.Authorization/roleDefinitions/{guid}"

    def assign(
        self,
        scope: str,
        guid: str,
        principal: str,
        principal_type: str,
        label: str,
        condition: str | None = None,
    ) -> None:
        name = azure_role_assignment_name(scope, guid, principal)
        path = f"{scope}/providers/Microsoft.Authorization/roleAssignments/{name}"
        properties: dict[str, Any] = {
            "roleDefinitionId": self.role_id(guid),
            "principalId": principal,
            "principalType": principal_type,
        }
        if condition is not None:
            properties.update({"condition": condition, "conditionVersion": "2.0"})
        existing = self.arm.get(path, AUTHORIZATION_API)
        if existing is not None and _covers(existing, {"properties": properties}):
            return
        try:
            self.arm.put(path, AUTHORIZATION_API, {"properties": properties})
        except ArmError as exc:
            if exc.status != 409 or exc.error != "RoleAssignmentExists":
                raise
            # The same role for the same principal exists under another name, made by hand;
            # without vecten's condition it would leave the identity unbounded.
            if condition is not None:
                raise Failure(
                    ExitCode.REFUSED,
                    f"{ROLE_NAMES.get(guid, guid)} for {label.split(':')[0]} already exists at "
                    f"{scope} without vecten's condition; remove that assignment and run "
                    "bootstrap again",
                ) from None
            return
        (self.ledger.updated if existing is not None else self.ledger.created).append(label)

    # --- steps -------------------------------------------------------------------------------

    def find_dns_zone_group(self) -> str:
        zones = self.arm.list(f"{self.sub}/providers/Microsoft.Network/dnszones", DNS_API)
        for zone in zones:
            if str(zone.get("name", "")).lower() == self.t.dns_zone.lower():
                return str(zone["id"]).split("/")[4]
        raise Failure(
            ExitCode.PREREQUISITE,
            f"no Azure DNS zone {self.t.dns_zone} in subscription {self.t.subscription}; create "
            "it there and delegate it from the parent domain, then run bootstrap again",
            details={"dns_zone": self.t.dns_zone},
        )

    def check_names(self, accounts: dict[str, str], vaults: list[str], vault_group: str) -> None:
        """Refuse, before any write, a global name another subscription or tenant holds.

        A name this environment already holds, or a vault it left soft-deleted, reads as
        unavailable too, so only names it does not hold are asked about.
        """
        taken = []
        for name, group in accounts.items():
            path = (
                f"{self.sub}/resourceGroups/{group}"
                f"/providers/Microsoft.Storage/storageAccounts/{name}"
            )
            if self.arm.get(path, STORAGE_API) is None and not self._available(
                "Microsoft.Storage", STORAGE_API, name, "Microsoft.Storage/storageAccounts"
            ):
                taken.append(name)
        for name in vaults:
            path = (
                f"{self.sub}/resourceGroups/{vault_group}"
                f"/providers/Microsoft.KeyVault/vaults/{name}"
            )
            deleted = (
                f"{self.sub}/providers/Microsoft.KeyVault/locations/{self.t.region}"
                f"/deletedVaults/{name}"
            )
            if (
                self.arm.get(path, VAULT_API) is None
                and self.arm.get(deleted, VAULT_API) is None
                and not self._available(
                    "Microsoft.KeyVault", VAULT_API, name, "Microsoft.KeyVault/vaults"
                )
            ):
                taken.append(name)
        if taken:
            raise Failure(
                ExitCode.REFUSED,
                f"{', '.join(taken)} is already taken elsewhere in Azure; storage account and "
                "vault names are global and derived from the subscription, project and "
                "environment, so choose another environment name",
            )

    def _available(self, namespace: str, api: str, name: str, kind: str) -> bool:
        doc = self.arm.post(
            f"{self.sub}/providers/{namespace}/checkNameAvailability",
            api,
            {"name": name, "type": kind},
        )
        return not (isinstance(doc, dict) and doc.get("nameAvailable") is False)

    def register_providers(self) -> None:
        for namespace in PROVIDERS:
            path = f"{self.sub}/providers/{namespace}"
            for _ in range(REGISTER_POLLS):
                state = (self.arm.get(path, GROUPS_API) or {}).get("registrationState")
                if state == "Registered":
                    break
                if state != "Registering":
                    self.arm.post(f"{path}/register", GROUPS_API)
                    self.ledger.updated.append(f"provider {namespace}")
                self.arm._sleep(5)
            else:
                raise Failure(ExitCode.TOOL_FAILED, f"Azure did not finish registering {namespace}")

    def _refuse_foreign(self, name: str, role: str, existing: dict | None) -> None:
        """Refuse a group of the expected name that another environment or no vecten bootstrap
        made. A group an earlier bootstrap of this environment tagged without its role is its
        own."""
        if existing is None:
            return
        tags = existing.get("tags") or {}
        owner = {key: tags.get(key) for key in (*self.tags, ROLE_TAG)}
        if all(owner[key] == value for key, value in self.tags.items()) and owner[ROLE_TAG] in (
            None,
            role,
        ):
            return
        marks = ", ".join(f"{k}={v}" for k, v in owner.items() if v is not None)
        raise Failure(
            ExitCode.REFUSED,
            f"resource group {name} exists with {marks or 'no vecten tags'}, not "
            f"{', '.join(f'{k}={v}' for k, v in self.tags.items())}, {ROLE_TAG}={role}; it "
            "belongs to another environment or was not made by vecten, so bootstrap leaves it "
            "alone",
            details={"group": name},
        )

    def check_groups(self, roles: dict[str, str]) -> None:
        """Refuse, before any write, a group of the expected name another environment holds."""
        for name, role in roles.items():
            self._refuse_foreign(
                name, role, self.arm.get(f"{self.sub}/resourceGroups/{name}", GROUPS_API)
            )

    def group(self, name: str, role: str) -> str:
        """Create or keep the group, reading it again at the write, since another run can
        make a group of that name after the check before any write.

        Azure ignores If-None-Match on a group and gives it no ETag, so nothing makes the
        create itself conditional: a group made in the instant between this read and the PUT
        takes this run's tags. Only a bootstrap of the same subscription, project and
        environment derives the name, and it writes the same tags, so that instant matters
        only to a group someone names deliberately, which this does not guard against."""
        path = f"{self.sub}/resourceGroups/{name}"
        existing = self.arm.get(path, GROUPS_API)
        self._refuse_foreign(name, role, existing)
        body = {"location": self.t.region, "tags": {**self.tags, ROLE_TAG: role}}
        if existing is None or not _covers(existing, body):
            self.arm.put(path, GROUPS_API, body)
            (self.ledger.updated if existing is not None else self.ledger.created).append(
                f"group {name}"
            )
        return path

    def account(self, group: str, name: str, blob_service: dict, container: str) -> str:
        path = f"{group}/providers/Microsoft.Storage/storageAccounts/{name}"
        self.ensure(
            path,
            STORAGE_API,
            {
                "location": self.t.region,
                "kind": "StorageV2",
                "sku": {"name": "Standard_LRS"},
                "tags": self.tags,
                "properties": {
                    "minimumTlsVersion": "TLS1_2",
                    "allowSharedKeyAccess": False,
                    "allowBlobPublicAccess": False,
                    "supportsHttpsTrafficOnly": True,
                    "defaultToOAuthAuthentication": True,
                },
            },
            f"storage account {name}",
        )
        self.ensure(
            f"{path}/blobServices/default",
            STORAGE_API,
            {"properties": blob_service},
            f"blob service of {name}",
        )
        container_path = f"{path}/blobServices/default/containers/{container}"
        self.ensure(
            container_path,
            STORAGE_API,
            {"properties": {"publicAccess": "None"}},
            f"container {name}/{container}",
        )
        return container_path

    def vault(self, group: str, name: str) -> str:
        path = f"{group}/providers/Microsoft.KeyVault/vaults/{name}"
        body: dict[str, Any] = {
            "location": self.t.region,
            "tags": self.tags,
            "properties": {
                "tenantId": self.t.tenant,
                "sku": {"family": "A", "name": "standard"},
                "enableRbacAuthorization": True,
                # Required unless recovering, though RBAC mode ignores it.
                "accessPolicies": [],
                "softDeleteRetentionInDays": SOFT_DELETE_DAYS,
                "publicNetworkAccess": "Enabled",
            },
        }
        if self.arm.get(path, VAULT_API) is None:
            deleted = self.arm.get(
                f"{self.sub}/providers/Microsoft.KeyVault/locations/{self.t.region}"
                f"/deletedVaults/{name}",
                VAULT_API,
            )
            if deleted is not None:
                recover = {**body, "properties": {**body["properties"], "createMode": "recover"}}
                self.arm.put(path, VAULT_API, recover)
                self.ledger.recovered.append(f"vault {name}")
        self.ensure(path, VAULT_API, body, f"vault {name}")
        return path

    def writer_role(self) -> str:
        guid = azure_writer_role_id(self.t.subscription)
        # Role names are unique in the tenant, which can hold several subscriptions.
        name = f"Vecten Blob Data Writer ({self.t.subscription[:8]})"
        self.ensure(
            self.role_id(guid),
            AUTHORIZATION_API,
            {
                "properties": {
                    "roleName": name,
                    "description": "Blob data actions only: no container delete or settings.",
                    "type": "CustomRole",
                    "assignableScopes": [self.sub],
                    "permissions": [
                        {
                            "actions": WRITER_ACTIONS,
                            "notActions": [],
                            "dataActions": WRITER_DATA_ACTIONS,
                            "notDataActions": [],
                        }
                    ],
                }
            },
            "role Vecten Blob Data Writer",
        )
        return guid

    def identity(self, group: str, name: str, subjects: dict[str, str]) -> dict[str, str]:
        path = f"{group}/providers/Microsoft.ManagedIdentity/userAssignedIdentities/{name}"
        found = self.ensure(
            path, IDENTITY_API, {"location": self.t.region, "tags": self.tags}, f"identity {name}"
        )
        # Azure refuses concurrent writes under one identity, so these go one at a time.
        for credential, subject in subjects.items():
            self.ensure(
                f"{path}/federatedIdentityCredentials/{credential}",
                IDENTITY_API,
                {
                    "properties": {
                        "issuer": GITHUB_ISSUER,
                        "subject": subject,
                        "audiences": [GITHUB_AUDIENCE],
                    }
                },
                f"federated credential {name}/{credential}",
            )
        properties = found.get("properties") or {}
        return {"principal": str(properties["principalId"]), "client": str(properties["clientId"])}

    def subjects(self, kinds: dict[str, str]) -> dict[str, str]:
        """One credential per kind and per form of the repository GitHub's `sub` takes."""
        return {
            f"github-{kind}-{n}": f"{prefix}:{suffix}"
            for kind, suffix in kinds.items()
            for n, prefix in enumerate(self.t.subject_prefixes, start=1)
        }


def deploy_condition(role_ids: Sequence[str]) -> str:
    """The deploy identity's boundary: create or delete only these roles, for service
    principals; the text of spike S3, which the sandbox proved."""
    roles = ", ".join(role_ids)
    checks = []
    for action, side in (("write", "Request"), ("delete", "Resource")):
        checks.append(
            "(\n (!(ActionMatches{'Microsoft.Authorization/roleAssignments/" + action + "'}))\n"
            " OR\n (\n"
            f"  @{side}[Microsoft.Authorization/roleAssignments:RoleDefinitionId] "
            f"ForAnyOfAnyValues:GuidEquals {{{roles}}}\n"
            "  AND\n"
            f"  @{side}[Microsoft.Authorization/roleAssignments:PrincipalType] "
            "ForAnyOfAnyValues:StringEqualsIgnoreCase {'ServicePrincipal'}\n"
            " )\n)"
        )
    return "\nAND\n".join(checks)


def state_condition(env: str) -> str:
    """Any blob action only on the environment's state blobs, and listing only under them:
    the `azurerm` backend locks by leasing the state blob and lists to find workspaces. The
    stored outputs sit beside the state, so the path names each state blob exactly."""
    prefix = f"{env}/"
    paths = " OR ".join(
        f"@Resource[{BLOB}:path] StringEquals '{state_key(env, root)}'"
        for root in ("azure", "snowflake")
    )
    read = f"ActionMatches{{'{BLOB}/read'}} AND NOT SubOperationMatches{{'Blob.List'}}"
    listing = f"ActionMatches{{'{BLOB}/read'}} AND SubOperationMatches{{'Blob.List'}}"
    others = "\n  ".join(
        f"AND !(ActionMatches{{'{BLOB}/{a}'}})"
        for a in ("write", "delete", "add/action", "move/action")
    )
    return (
        f"(\n (\n  !({read})\n  {others}\n )\n OR\n (\n"
        f"  {paths}\n )\n)\nAND\n(\n"
        f" (\n  !({listing})\n )\n OR\n (\n"
        f"  @Request[{BLOB}:prefix] StringStartsWith '{prefix}'\n )\n)"
    )


def prepare(arm: Arm, target: Target) -> Prepared:
    b = _Bootstrap(arm, target)
    t = target
    dns_group = b.find_dns_zone_group()
    prefix = name_prefix(t.project, t.env)
    env_group_name, state_group_name = azure_group_names(t.subscription, t.project, t.env)
    b.check_groups({env_group_name: "environment", state_group_name: "state"})
    state_account = azure_account_name(t.subscription, t.project, t.env, "state")
    backups_account = azure_account_name(t.subscription, t.project, t.env, "backups")
    env_account = azure_account_name(t.subscription, t.project, t.env, "env")
    vault_prefix = azure_vault_prefix(t.subscription, t.project, t.env)
    b.check_names(
        {
            state_account: state_group_name,
            backups_account: state_group_name,
            env_account: env_group_name,
        },
        [f"{vault_prefix}-{scope}" for scope in SCOPES],
        env_group_name,
    )

    b.register_providers()
    env_group = b.group(env_group_name, "environment")
    state_group = b.group(state_group_name, "state")
    tfstate = b.account(
        state_group,
        state_account,
        {
            "isVersioningEnabled": True,
            "containerDeleteRetentionPolicy": {"enabled": True, "days": SOFT_DELETE_DAYS},
        },
        STATE_CONTAINER,
    )
    backups = b.account(
        state_group,
        backups_account,
        {
            "isVersioningEnabled": True,
            "deleteRetentionPolicy": {"enabled": True, "days": SOFT_DELETE_DAYS},
            "containerDeleteRetentionPolicy": {"enabled": True, "days": SOFT_DELETE_DAYS},
        },
        BACKUPS_CONTAINER,
    )
    backups_account_path = backups.split("/blobServices/")[0]
    vaults = {scope: b.vault(env_group, f"{vault_prefix}-{scope}") for scope in SCOPES}
    writer = b.writer_role()
    deploy = b.identity(
        state_group, f"{prefix}-deploy", b.subjects({"environment": f"environment:{t.env}"})
    )
    plan = b.identity(
        state_group,
        f"{prefix}-plan",
        b.subjects({"pull-request": "pull_request", "branch": f"ref:refs/heads/{t.branch}"}),
    )

    sp = "ServicePrincipal"
    zone = f"{b.sub}/resourceGroups/{dns_group}/providers/Microsoft.Network/dnszones/{t.dns_zone}"
    boundary = deploy_condition([SECRETS_USER, SECRETS_OFFICER, BLOB_READER, writer])
    b.assign(env_group, CONTRIBUTOR, deploy["principal"], sp, "deploy: Contributor")
    b.assign(env_group, RBAC_ADMINISTRATOR, deploy["principal"], sp, "deploy: boundary", boundary)
    for scope, vault in vaults.items():
        b.assign(vault, SECRETS_OFFICER, deploy["principal"], sp, f"deploy: vault {scope}")
        b.assign(vault, SECRETS_OFFICER, t.operator_id, t.operator_type, f"operator: vault {scope}")
    # CI reaches the state through the writer role: Storage Blob Data Contributor would also
    # let a workflow delete the state container, which no condition limits.
    b.assign(tfstate, writer, deploy["principal"], sp, "deploy: state")
    b.assign(tfstate, BLOB_CONTRIBUTOR, t.operator_id, t.operator_type, "operator: state")
    for who, principal, kind in (
        ("deploy", deploy["principal"], sp),
        ("operator", t.operator_id, t.operator_type),
    ):
        b.assign(env_group, BLOB_CONTRIBUTOR, principal, kind, f"{who}: environment blobs")
    b.assign(zone, DNS_ZONE_CONTRIBUTOR, deploy["principal"], sp, "deploy: DNS zone")
    b.assign(env_group, READER, plan["principal"], sp, "plan: Reader")
    b.assign(tfstate, writer, plan["principal"], sp, "plan: state lease", state_condition(t.env))
    for guid, label in ((BLOB_CONTRIBUTOR, "backups"), (BLOB_DELEGATOR, "backups delegation")):
        b.assign(backups_account_path, guid, t.operator_id, t.operator_type, f"operator: {label}")

    cloud_ids = {
        "subscription": t.subscription,
        "tenant": t.tenant,
        "resource_group": env_group_name,
        "state_group": state_group_name,
        "state_account": state_account,
        "backups_account": backups_account,
        "env_account": env_account,
        "vault_prefix": vault_prefix,
        "dns_zone_group": dns_group,
        "writer_role": writer,
        "deploy_client": deploy["client"],
        "plan_client": plan["client"],
    }
    return Prepared(
        state_bucket=state_account,
        cloud_ids=cloud_ids,
        environment_variables=_github_variables(
            DEPLOY_VARIABLES, deploy["client"], t.tenant, t.subscription
        ),
        repository_variables=_github_variables(
            plan_variable_names(t.env), plan["client"], t.tenant, t.subscription
        ),
        report={
            "deploy_identity": f"{prefix}-deploy",
            "plan_identity": f"{prefix}-plan",
            "created": b.ledger.created,
            "updated": b.ledger.updated,
            "recovered": b.ledger.recovered,
            "state_key": state_key(t.env, "azure"),
        },
    )
