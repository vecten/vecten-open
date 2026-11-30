"""Azure as `vecten.deploy.control.ControlPlane`: bootstrap, then provisioning, shipping,
admin access and destroy as they are built.

The CLI signs with `DefaultAzureCredential`: the human's `az` login on the laptop, the
workflow's federated identity in CI, where `AZURE_SUBSCRIPTION_ID` names the subscription.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NoReturn

from vecten.deploy.azure import bootstrap
from vecten.deploy.azure.arm import Arm
from vecten.deploy.control import CloudBootstrap
from vecten.deploy.tfvars import check_tfvars
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import provider_factory, register_provider, scope_for
from vecten_shared.provider.azure import AzureRuntimeProvider, azure_secret_name

CLOUD_ROOT = "azure"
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

    # --- built in the next pull requests -------------------------------------------------------

    def _not_yet(self, member: str) -> NoReturn:
        raise Failure(
            ExitCode.REFUSED, f"{member} is not yet available on Azure in this vecten release"
        )

    def terraform_roots(self, env: str, *, cloud_only: bool = False, read_only: bool = False):
        self._not_yet("deploy")

    def backend_config(self, env: str, root: Any) -> dict[str, str]:
        self._not_yet("deploy")

    def terraform_env(self) -> dict[str, str]:
        self._not_yet("deploy")

    def store_outputs(self, raw: dict[str, Any]) -> Any:
        self._not_yet("deploy")

    def stored_outputs(self) -> Any:
        self._not_yet("deploy")

    def outputs_location(self) -> str:
        self._not_yet("deploy")

    def forget_outputs(self) -> list[str]:
        self._not_yet("destroy")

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

    def read_object(self, key: str) -> bytes | None:
        self._not_yet("issues")

    def read_state_object(self, key: str) -> bytes | None:
        self._not_yet("deploy")

    def secret_id(self, name: str) -> str:
        return f"{self._vault_prefix()}-{scope_for(name)}/{azure_secret_name(name)}"


def register() -> None:
    """Hold the `azure` slot unless something other than the runtime class already holds it;
    code on the VMs never imports this module, so it keeps the runtime class's guard."""
    current = provider_factory("azure")
    if current is None or current is AzureRuntimeProvider:
        register_provider("azure", AzureControlPlane)


register()
