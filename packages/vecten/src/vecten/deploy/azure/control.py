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
import tempfile
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

from vecten import git_extensions
from vecten.deploy.azure import bootstrap
from vecten.deploy.azure import ship as ship_mod
from vecten.deploy.azure.arm import Arm, ArmError
from vecten.deploy.bundle import build_host_bundle, prepare_bundle_metadata
from vecten.deploy.control import CloudBootstrap
from vecten.deploy.guards import require_bootstrapped
from vecten.deploy.outputs import (
    outputs_key,
    outputs_text,
    parse_stored_outputs,
    save_outputs,
    write_outputs,
)
from vecten.deploy.shipping import ensure_airflow_secrets, ship_order
from vecten.deploy.snowflake import snowflake_root
from vecten.deploy.terraform import TerraformRoot, state_key
from vecten.deploy.tfvars import check_tfvars, root_var_file
from vecten_shared.azure_clients import (
    azure_reason,
    github_federation,
    github_federation_missing,
)
from vecten_shared.config import VectenConfig
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import provider_factory, register_provider, scope_for
from vecten_shared.provider.azure import AzureRuntimeProvider, azure_secret_name
from vecten_shared.provider.environment import (
    EnvironmentOutputs,
    PostgresOutput,
    environment_file,
)
from vecten_shared.storage import open_store
from vecten_shared.storage.azure import AzureBlobStore

CLOUD_ROOT = "azure"
SERVER_API = "2024-08-01"
PUBLIC_CIDRS = "database_public_cidrs"
STATE_CONTAINER = "tfstate"
# The cloud root's variables, each from the `cloud_ids` fact bootstrap recorded.
ROOT_VARS = (
    ("resource_group_name", "resource_group"),
    ("vault_prefix", "vault_prefix"),
    ("storage_account_name", "env_account"),
    ("dns_zone_resource_group", "dns_zone_group"),
)
# The keys of the instances the root makes, which name its servers.
POSTGRES_KEYS = ("state", "warehouse")
SUBSCRIPTION_VAR = "AZURE_SUBSCRIPTION_ID"
LOGIN_HINT = "not signed in to Azure; run `az login`, then `az account set --subscription <id>`"


def _public_access(server: dict[str, Any] | None) -> Any:
    properties = (server or {}).get("properties") or {}
    return (properties.get("network") or {}).get("publicNetworkAccess")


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

    # The operator's login holds a role on every vault, so a vault that refuses its listing is
    # an error to report, not a scope to skip.
    skips_refused_vaults = False

    cloud: str = CLOUD_ROOT
    # The plan identity cannot read Key Vault secret values, which a refresh of a secret
    # reads, and the role that could reads every secret.
    cloud_only_plans_refresh: bool = False
    admin_grants: tuple[str, ...] = ("azure_pg_admin",)
    # Flexible Server has no deletion protection, and a lock would need rights that let CI
    # lift it, so the apply refuses instead.
    guarded_resources: tuple[str, ...] = ("azurerm_postgresql_flexible_server",)

    def __init__(self, project_root: Path, env: str):
        # `<prefix>-state` names an environment's state group, so an environment whose name
        # ends in `-state` would name its environment group after another one's state group.
        if env.endswith("-state"):
            raise Failure(
                ExitCode.USAGE,
                f"environment {env!r} ends in -state, which Azure reserves for state resource "
                "groups; choose another name",
            )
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
        arm = self._arm_env()
        roots = [
            TerraformRoot(
                CLOUD_ROOT,
                root_dir,
                state_key(env, CLOUD_ROOT),
                root_var_file(env),
                extra_vars=(
                    *((var, self.cloud_id(fact)) for var, fact in ROOT_VARS),
                    ("blob_writer_role_id", self.writer_role_id()),
                    (
                        "postgres_current_storage_gb",
                        json.dumps(self._current_storage_gb(), separators=(",", ":")),
                    ),
                ),
                env=arm,
            )
        ]
        if cloud_only:
            return roots
        snowflake = snowflake_root(self.project_root, self.config(), env, self, read_only=read_only)
        if snowflake is not None:
            # Its state sits in the same account, which its backend signs in to as well.
            roots.append(replace(snowflake, env={**arm, **(snowflake.env or {})}))
        return roots

    def _current_storage_gb(self) -> dict[str, int]:
        """What each existing server holds now, which the root asks for at least: auto-grow
        raises a server past its tier, and the provider replaces a server asked for less.

        The servers are listed in the environment's group, which the plan identity reads as
        Reader; it reads no blob but the state's, so the stored outputs are out of its reach.
        A server's name ends in `-<key>-<last six characters of the env account>`.
        """
        try:
            servers = Arm().list(
                f"/subscriptions/{self.cloud_id('subscription')}/resourceGroups/"
                f"{self.cloud_id('resource_group')}/providers/Microsoft.DBforPostgreSQL/"
                "flexibleServers",
                SERVER_API,
            )
        except ArmError as exc:
            # A group not there yet holds no server whose storage there is to keep.
            if exc.status != 404:
                raise
            servers = []
        suffix = self.cloud_id("env_account")[-6:]
        sizes: dict[str, int] = {}
        for server in servers:
            name = str(server.get("name") or "")
            size = ((server.get("properties") or {}).get("storage") or {}).get("storageSizeGB")
            for key in POSTGRES_KEYS:
                if name.endswith(f"-{key}-{suffix}") and isinstance(size, int):
                    sizes[key] = size
        return sizes

    def backend_config(self, env: str, root: TerraformRoot) -> dict[str, str]:
        # `use_azuread_auth` is fixed in the rendered backend block.
        return {
            "storage_account_name": require_bootstrapped(self.config(), env),
            "container_name": STATE_CONTAINER,
            "key": root.key,
        }

    def terraform_env(self) -> dict[str, str]:
        """Nothing: Azure signs Terraform in through `az` or the job's OIDC token, never a
        secret, and the IDs the roots need sit in each root's own environment."""
        return {}

    def _arm_env(self) -> dict[str, str]:
        """The subscription and tenant for `azurerm` and its backend; in CI, the federated
        identity, which they sign in as with a fresh GitHub token for each Azure token (S8)."""
        missing = github_federation_missing()
        if missing:
            raise Failure(
                ExitCode.CONFIG,
                f"this job names AZURE_CLIENT_ID but lacks {', '.join(missing)}, so it could not "
                "sign in to Azure with its OIDC token; set them in the workflow",
            )
        env = {
            "ARM_SUBSCRIPTION_ID": self.cloud_id("subscription"),
            "ARM_TENANT_ID": self.cloud_id("tenant"),
        }
        if github_federation():
            env.update({"ARM_USE_OIDC": "true", "ARM_CLIENT_ID": os.environ["AZURE_CLIENT_ID"]})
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

    # --- around the apply -----------------------------------------------------------------------

    def check_refresh_safe(self) -> None:
        """Nothing to refuse: no Azure resource holds a credential a refresh would read into
        the plan, since the admin passwords and secret values are write-only."""

    def before_cloud_apply(self) -> None:
        """Nothing to bring in line before the apply."""

    def _server_path(self, instance: PostgresOutput) -> str:
        server = instance.host.split(".", 1)[0]
        return (
            f"/subscriptions/{self.cloud_id('subscription')}/resourceGroups/"
            f"{self.cloud_id('resource_group')}/providers/Microsoft.DBforPostgreSQL/"
            f"flexibleServers/{server}"
        )

    def _admin_credential(self, instance: PostgresOutput) -> tuple[str, str]:
        """The user name and password in the instance's `SETUP_<KEY>_ADMIN_PASSWORD` secret."""
        name = instance.master_secret
        try:
            raw = self.get_secret(name)
        except Failure as failure:
            if failure.code != ExitCode.PREREQUISITE:
                raise
            state = "is not set" if "is not set" in failure.message else "holds no value"
            raise Failure(
                ExitCode.PREREQUISITE,
                f"the admin secret {name} {state}; run `vecten deploy --env {self.env}` again, "
                "whose apply writes it",
                details={"secret": name},
            ) from None
        try:
            doc = json.loads(raw)
            user, password = doc["username"], doc["password"]
        except ValueError, KeyError, TypeError:
            user = password = None
        if not isinstance(user, str) or not isinstance(password, str) or not password:
            raise Failure(
                ExitCode.TOOL_FAILED,
                f"the admin secret {name} is not username/password JSON",
                details={"secret": name},
            )
        return user, password

    def after_cloud_apply(self, outputs: EnvironmentOutputs) -> None:
        """Refuse a public endpoint tfvars no longer asks for, then set each server's
        administrator to the password its secret holds.

        The secret is the truth: the provider sends the server a password only when its
        version changes, while every apply draws a new ephemeral one for the secret, so an
        apply that stops between the two leaves them apart until this runs. Every secret is
        read before the first password is set, so a missing one changes no server.
        """
        values = check_tfvars(self.project_root, self.config(), self.env)
        arm = Arm()
        instances = sorted(outputs.postgres.items())
        if not values.get(PUBLIC_CIDRS):
            # Only Azure's explicit Disabled proves the server private; a missing or unknown
            # state is no proof either way.
            states = {
                self._server_path(instance).rsplit("/", 1)[-1]: _public_access(
                    arm.get(self._server_path(instance), SERVER_API)
                )
                for _, instance in instances
            }
            unproven = {name: state for name, state in states.items() if state != "Disabled"}
            if unproven:
                found = ", ".join(
                    f"{name} ({state or 'not reported'})" for name, state in unproven.items()
                )
                raise Failure(
                    ExitCode.REFUSED,
                    f"public access on {found} is not Disabled although "
                    f"deploy/envs/{self.env}.tfvars sets no {PUBLIC_CIDRS}; the apply should have "
                    "closed it, so check the server in the Azure portal",
                    details={"servers": unproven},
                )
        credentials = [(instance, self._admin_credential(instance)) for _, instance in instances]
        for instance, (_, password) in credentials:
            arm.patch(
                self._server_path(instance),
                SERVER_API,
                {"properties": {"administratorLoginPassword": password}},
            )

    def lift_protection(
        self,
        terraform: Any,
        root: TerraformRoot,
        state: list[str],
        *,
        checked: set[str],
        absent: list[str],
    ) -> TerraformRoot:
        """Unchanged: Azure's servers carry no deletion protection, so the final dumps are
        their only guard on destroy."""
        return root

    # --- add-admin ----------------------------------------------------------------------------

    def require_admin_access(self) -> None:
        """Refuse unless tfvars opens the servers' public endpoint: Azure's tunnel service,
        Bastion, is billed per environment, and Run Command carries no stream."""
        values = check_tfvars(self.project_root, self.config(), self.env)
        if not values.get(PUBLIC_CIDRS):
            raise Failure(
                ExitCode.REFUSED,
                f"vecten user add-admin reaches the warehouse over its public endpoint, which "
                f"deploy/envs/{self.env}.tfvars does not open: set {PUBLIC_CIDRS} to the "
                f'addresses you connect from (for example ["203.0.113.7/32"]), run '
                f"`vecten deploy --env {self.env}`, then retry",
            )

    def master_credential(self, instance: PostgresOutput) -> tuple[str, str]:
        return self._admin_credential(instance)

    @contextmanager
    def admin_connection(
        self, outputs: EnvironmentOutputs, instance: PostgresOutput
    ) -> Generator[dict[str, Any]]:
        """The server's own name, which resolves to its public endpoint outside the network,
        verified with its name and chain against public roots: Azure's server certificates
        chain to DigiCert Global Root G2 (spike S1), which certifi carries."""
        import certifi

        yield {
            "host": instance.host,
            "port": instance.port,
            "sslmode": "verify-full",
            "sslrootcert": certifi.where(),
        }

    def secret_id(self, name: str) -> str:
        return f"{self._vault_prefix()}-{scope_for(name)}/{azure_secret_name(name)}"

    # --- shipping and destroy -----------------------------------------------------------------

    def ship_hosts(
        self,
        project_root: Path,
        config: VectenConfig,
        env: str,
        outputs: EnvironmentOutputs,
        commit: str,
        *,
        sources: Mapping[str, Path] | None = None,
    ) -> list[str]:
        """Build and ship one bundle per host, setup host first; stops at the first failure.

        Each bundle records the client ID of its VM's identity, read from the VM, because the
        outputs every cloud shares carry none and the agent signs everything with it.
        """
        self._check_env(env)
        shipped: list[str] = []
        self.orphaned_volumes = {}
        metadata = prepare_bundle_metadata(
            project_root,
            config,
            commit,
            with_mcp=any("mcp" in host.components for host in outputs.hosts.values()),
        )
        arm = Arm()
        with tempfile.TemporaryDirectory(prefix="vecten-bundles-") as tmp:
            if sources is None:
                # Every source is fetched and checked before any host changes.
                sources = git_extensions.write_sources(project_root, config, Path(tmp) / "sources")
            for host in ship_order(outputs):
                client_id = ship_mod.host_client_id(arm, outputs.hosts[host].instance_id)
                bundle = build_host_bundle(
                    project_root,
                    config,
                    env,
                    outputs,
                    host,
                    commit,
                    Path(tmp),
                    metadata=metadata,
                    sources=sources,
                    host_extra={"client_id": client_id},
                )
                runs_airflow = "platform" in outputs.hosts[host].components
                self.orphaned_volumes[host] = ship_mod.ship_host(
                    outputs,
                    host,
                    bundle,
                    commit,
                    client_id,
                    # Under the host's lock, so two ships cannot each generate a set.
                    prepare=partial(ensure_airflow_secrets, self) if runs_airflow else lambda: None,
                )
                shipped.append(host)
        return shipped

    def final_snapshots(
        self,
        outputs: EnvironmentOutputs,
        now: datetime,
        *,
        on_created: Callable[[str], None],
        absent: list[str],
        expires: dict[str, str],
    ) -> list[str]:
        """A `pg_dump` of every database into the backups account, which outlives the
        environment; Azure keeps a dropped server's backups only days. No expiry to report."""
        return ship_mod.final_dumps(
            outputs,
            self.config().project.name,
            self.env,
            now,
            self.cloud_id("backups_account"),
            {key: self._server_path(instance) for key, instance in outputs.postgres.items()},
            on_created=on_created,
            absent=absent,
        )


def register() -> None:
    """Hold the `azure` slot unless something other than the runtime class already holds it;
    code on the VMs never imports this module, so it keeps the runtime class's guard."""
    current = provider_factory("azure")
    if current is None or current is AzureRuntimeProvider:
        register_provider("azure", AzureControlPlane)


register()
