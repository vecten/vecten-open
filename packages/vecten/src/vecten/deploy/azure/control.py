"""Azure as `vecten.deploy.control.ControlPlane`: bootstrap, then provisioning, shipping,
admin access and destroy as they are built.

The CLI signs with `DefaultAzureCredential`: the human's `az` login on the laptop, the
workflow's federated identity in CI, where `AZURE_SUBSCRIPTION_ID` names the subscription.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NoReturn

from vecten.deploy.azure import bootstrap
from vecten.deploy.azure.arm import Arm
from vecten.deploy.control import CloudBootstrap
from vecten.deploy.guards import require_bootstrapped
from vecten.deploy.outputs import (
    outputs_key,
    outputs_text,
    parse_stored_outputs,
    save_outputs,
    write_outputs,
)
from vecten.deploy.snowflake import snowflake_root
from vecten.deploy.terraform import TerraformRoot, state_key
from vecten.deploy.tfvars import check_tfvars, root_var_file
from vecten_shared.azure_clients import azure_reason
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import provider_factory, register_provider, scope_for
from vecten_shared.provider.azure import AzureRuntimeProvider, azure_secret_name
from vecten_shared.provider.environment import EnvironmentOutputs, environment_file
from vecten_shared.storage import open_store
from vecten_shared.storage.azure import AzureBlobStore

CLOUD_ROOT = "azure"
STATE_CONTAINER = "tfstate"
# The cloud root's variables, each from the `cloud_ids` fact bootstrap recorded.
ROOT_VARS = (
    ("resource_group_name", "resource_group"),
    ("vault_prefix", "vault_prefix"),
    ("storage_account_name", "env_account"),
    ("dns_zone_resource_group", "dns_zone_group"),
)
SUBSCRIPTION_VAR = "AZURE_SUBSCRIPTION_ID"
LOGIN_HINT = "not signed in to Azure; run `az login`, then `az account set --subscription <id>`"


def az_account() -> dict[str, Any]:
    """`az account show`: the subscription the human's login acts in."""
    try:
        done = subprocess.run(
            ["az", "account", "show", "-o", "json"], capture_output=True, text=True, timeout=60
        )
    except FileNotFoundError:
        raise Failure(ExitCode.PREREQUISITE, "the Azure CLI `az` is not installed") from None
    if done.returncode != 0:
        raise Failure(ExitCode.PREREQUISITE, LOGIN_HINT)
    try:
        account = json.loads(done.stdout)
    except ValueError:
        raise Failure(ExitCode.PREREQUISITE, LOGIN_HINT) from None
    if not isinstance(account, dict) or not account.get("id"):
        raise Failure(ExitCode.PREREQUISITE, LOGIN_HINT)
    return account


class AzureControlPlane(AzureRuntimeProvider):
    """The Azure control plane (`vecten.deploy.control.ControlPlane`)."""

    cloud = CLOUD_ROOT
    # The plan identity cannot read Key Vault secret values, which a refresh of a secret
    # reads, and the role that could reads every secret.
    cloud_only_plans_refresh = False
    admin_grants = ("azure_pg_admin",)
    # Flexible Server has no deletion protection, and a lock would need rights that let CI
    # lift it, so the apply refuses instead.
    guarded_resources = ("azurerm_postgresql_flexible_server",)

    def __init__(self, project_root: Path, env: str):
        super().__init__(project_root, env)
        self.orphaned_volumes: dict[str, list[str]] = {}
        self._subscription: str | None = None
        self._tenant: str | None = None

    def may_write(self, name: str) -> bool:
        return True

    def cloud_id(self, name: str) -> str:
        """The `cloud_ids` fact `name` that bootstrap recorded; refuses when it is missing."""
        facts = self.config().environments.get(self.env)
        found = facts.cloud_ids.get(name) if facts else None
        if not found:
            raise Failure(
                ExitCode.PREREQUISITE,
                f'vecten.toml: [environments.{self.env}] cloud_ids["{name}"] is not set; run '
                f"`vecten bootstrap --env {self.env}`",
            )
        return found

    def writer_role_id(self) -> str:
        """The blob writer role's resource ID; vecten.toml records its name alone."""
        return (
            f"/subscriptions/{self.cloud_id('subscription')}/providers/"
            f"Microsoft.Authorization/roleDefinitions/{self.cloud_id('writer_role')}"
        )

    def _vault_prefix(self) -> str:
        # Bootstrap creates the vaults, so `secret set` works before the first deploy.
        return self.cloud_id("vault_prefix")

    def check_login(self) -> str:
        """The subscription the login acts in, after Azure issued it a token."""
        subscription = os.environ.get(SUBSCRIPTION_VAR)
        tenant = None
        if not subscription:
            account = az_account()
            subscription, tenant = str(account["id"]), account.get("tenantId")
        claims = bootstrap.token_claims()
        self._subscription = subscription
        self._tenant = str(claims.get("tid") or tenant or "")
        return subscription

    def bootstrap_env(
        self,
        env: str,
        repository: str,
        branch: str,
        account: str,
        *,
        subject_prefixes: Sequence[str],
    ) -> CloudBootstrap:
        """The groups, accounts, vaults, writer role, identities and role assignments of
        `env`; CI signs in through federated credentials, so GitHub gets variables only."""
        self._check_env(env)
        if self._subscription != account:
            self.check_login()
        values = check_tfvars(self.project_root, self.config(), env)
        operator_id, operator_type = bootstrap.operator_principal()
        target = bootstrap.Target(
            project=self.config().project.name,
            env=env,
            region=str(values["region"]),
            subscription=account,
            tenant=self._tenant or "",
            dns_zone=str(values["dns_zone"]),
            branch=branch,
            subject_prefixes=tuple(subject_prefixes),
            operator_id=operator_id,
            operator_type=operator_type,
        )
        prepared = bootstrap.prepare(Arm(), target)
        return CloudBootstrap(
            state_bucket=prepared.state_bucket,
            environment_variables=prepared.environment_variables,
            repository_variables=prepared.repository_variables,
            report=prepared.report,
            cloud_ids=prepared.cloud_ids,
        )

    # --- Terraform ---------------------------------------------------------------------------

    def terraform_roots(
        self, env: str, *, cloud_only: bool = False, read_only: bool = False
    ) -> list[TerraformRoot]:
        """The cloud root, then any Snowflake root, which shares the state account.

        The cloud root takes the names bootstrap recorded as `-var`s: they are names, not
        secrets, and tfvars must not repeat them.
        """
        self._check_env(env)
        root_dir = self.project_root / "deploy" / "terraform" / CLOUD_ROOT
        if not (root_dir / "main.tf").is_file():
            raise Failure(
                ExitCode.CONFIG,
                f"deploy/terraform/{CLOUD_ROOT}/main.tf is missing; run `vecten init --deploy`",
            )
        roots = [
            TerraformRoot(
                CLOUD_ROOT,
                root_dir,
                state_key(env, CLOUD_ROOT),
                root_var_file(env),
                extra_vars=(
                    *((var, self.cloud_id(fact)) for var, fact in ROOT_VARS),
                    ("blob_writer_role_id", self.writer_role_id()),
                ),
            )
        ]
        if cloud_only:
            return roots
        snowflake = snowflake_root(self.project_root, self.config(), env, self, read_only=read_only)
        if snowflake is not None:
            roots.append(snowflake)
        return roots

    def backend_config(self, env: str, root: TerraformRoot) -> dict[str, str]:
        # `use_azuread_auth` is fixed in the rendered backend block.
        return {
            "storage_account_name": require_bootstrapped(self.config(), env),
            "container_name": STATE_CONTAINER,
            "key": root.key,
        }

    def terraform_env(self) -> dict[str, str]:
        """The subscription and tenant for `azurerm`; in CI, the federated identity, which
        the provider signs in as with a fresh GitHub token for each Azure token (S8)."""
        env = {
            "ARM_SUBSCRIPTION_ID": self.cloud_id("subscription"),
            "ARM_TENANT_ID": self.cloud_id("tenant"),
        }
        client = os.environ.get("AZURE_CLIENT_ID")
        if os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL") and client:
            env.update({"ARM_USE_OIDC": "true", "ARM_CLIENT_ID": client})
        return env

    # --- outputs and the state account -------------------------------------------------------

    def _state(self) -> AzureBlobStore:
        return AzureBlobStore(require_bootstrapped(self.config(), self.env), STATE_CONTAINER, "")

    def _state_url(self, key: str) -> str:
        return f"az://{require_bootstrapped(self.config(), self.env)}/{STATE_CONTAINER}/{key}"

    def _read(self, store: AzureBlobStore, key: str, where: str) -> bytes | None:
        from azure.core.exceptions import AzureError

        try:
            return store.get(key)
        except AzureError as exc:
            raise Failure(
                ExitCode.TOOL_FAILED, f"reading {where} failed: {azure_reason(exc)}"
            ) from None

    def outputs_location(self) -> str:
        return self._state_url(outputs_key(self.env))

    def store_outputs(self, raw: dict[str, Any]) -> EnvironmentOutputs:
        from azure.core.exceptions import AzureError

        outputs = write_outputs(self.project_root, self.env, raw)
        # `ship` reads the hosts through `outputs()`, which must not answer from an earlier
        # read of the file this apply replaced.
        self._outputs = outputs
        try:
            self._state().put(outputs_key(self.env), outputs_text(outputs).encode("utf-8"))
        except AzureError as exc:
            raise Failure(
                ExitCode.TOOL_FAILED,
                f"writing {self.outputs_location()} failed: {azure_reason(exc)}",
            ) from None
        return outputs

    def stored_outputs(self) -> EnvironmentOutputs | None:
        body = self._read(self._state(), outputs_key(self.env), self.outputs_location())
        if body is None:
            return None
        outputs = parse_stored_outputs(body, self.outputs_location(), self.env)
        save_outputs(self.project_root, self.env, outputs)
        self._outputs = outputs
        return outputs

    def forget_outputs(self) -> list[str]:
        """Remove the environment's outputs from the state account and the project, so `ship`
        finds no hosts to reach; returns what could not be removed and never raises."""
        from azure.core.exceptions import AzureError

        left: list[str] = []
        try:
            self._state().delete(outputs_key(self.env))
        except Failure as failure:
            left.append(f"the stored {outputs_key(self.env)} ({failure.message})")
        except AzureError as exc:
            left.append(f"{self.outputs_location()} ({azure_reason(exc)})")
        path = environment_file(self.project_root, self.env)
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            left.append(f"{path} ({type(exc).__name__})")
        self._outputs = None
        return left

    def read_object(self, key: str) -> bytes | None:
        bucket = self.outputs().bucket
        store = open_store(bucket)
        assert isinstance(store, AzureBlobStore)
        return self._read(store, key, f"{bucket}/{key}")

    def read_state_object(self, key: str) -> bytes | None:
        return self._read(self._state(), key, self._state_url(key))

    def state_lock(self, root: TerraformRoot) -> tuple[dict[str, Any], str, str] | None:
        """Who holds `root`'s state, when another run does: the `azurerm` backend locks by
        leasing the state blob and records the lock in its `terraformlockid` metadata."""
        from azure.core.exceptions import AzureError

        lock = self._state_url(root.key)
        try:
            found = self._state().lease(root.key)
        except AzureError as exc:
            raise Failure(
                ExitCode.TOOL_FAILED, f"reading {lock} failed: {azure_reason(exc)}"
            ) from None
        if found is None or not found[0]:
            return None
        try:
            record = json.loads(base64.b64decode(found[1].get("terraformlockid", "")))
        except binascii.Error, ValueError:
            record = None
        account = require_bootstrapped(self.config(), self.env)
        remedy = (
            f"break the lease on {lock} (az storage blob lease break --account-name {account} "
            f"--container-name {STATE_CONTAINER} --blob-name {root.key} --auth-mode login)"
        )
        return (record if isinstance(record, dict) else {}), lock, remedy

    # --- built in the next pull requests -------------------------------------------------------

    def _not_yet(self, member: str) -> NoReturn:
        raise Failure(
            ExitCode.REFUSED, f"{member} is not yet available on Azure in this vecten release"
        )

    def check_refresh_safe(self) -> None:
        self._not_yet("deploy")

    def before_cloud_apply(self) -> None:
        self._not_yet("deploy")

    def after_cloud_apply(self, outputs: Any) -> None:
        self._not_yet("deploy")

    def ship_hosts(self, *args: Any, **kwargs: Any) -> list[str]:
        self._not_yet("ship")

    def final_snapshots(self, *args: Any, **kwargs: Any) -> list[str]:
        self._not_yet("destroy")

    def lift_protection(self, *args: Any, **kwargs: Any) -> Any:
        self._not_yet("destroy")

    def require_admin_access(self) -> None:
        self._not_yet("user add-admin")

    def master_credential(self, instance: Any) -> tuple[str, str]:
        self._not_yet("user add-admin")

    def admin_connection(self, outputs: Any, instance: Any) -> Any:
        self._not_yet("user add-admin")

    def secret_id(self, name: str) -> str:
        return f"{self._vault_prefix()}-{scope_for(name)}/{azure_secret_name(name)}"


def register() -> None:
    """Hold the `azure` slot unless something other than the runtime class already holds it;
    code on the VMs never imports this module, so it keeps the runtime class's guard."""
    current = provider_factory("azure")
    if current is None or current is AzureRuntimeProvider:
        register_provider("azure", AzureControlPlane)


register()
