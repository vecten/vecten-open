"""Google Cloud as `vecten.deploy.control.ControlPlane`: bootstrap, provisioning, admin access,
shipping by pull and destroy.

The CLI signs with Google's application default credentials: the human's login on the laptop, the
workflow's federated identity in CI.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from vecten import git_extensions
from vecten.deploy.bundle import build_host_bundle, prepare_bundle_metadata
from vecten.deploy.control import (
    DESTROYING_VAR,
    CloudBootstrap,
    apply_update_only,
    lift_targets,
    postgres_keys,
)
from vecten.deploy.gcp import bootstrap, sql
from vecten.deploy.gcp import ship as ship_mod
from vecten.deploy.gcp.api import Api
from vecten.deploy.guards import in_actions, require_bootstrapped
from vecten.deploy.names import account_email, gcp_host_accounts, rds_identifier
from vecten.deploy.outputs import (
    outputs_key,
    outputs_text,
    parse_stored_outputs,
    save_outputs,
    write_outputs,
)
from vecten.deploy.shipping import ship_order
from vecten.deploy.snowflake import snowflake_root
from vecten.deploy.terraform import TerraformRoot
from vecten.deploy.tfvars import check_tfvars, environment_projects, root_var_file
from vecten_shared import google_clients
from vecten_shared.config import VectenConfig
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import provider_factory, register_provider
from vecten_shared.provider.environment import (
    EnvironmentOutputs,
    PostgresOutput,
    environment_file,
)
from vecten_shared.provider.gcp import GcpRuntimeProvider, gcp_secret_name
from vecten_shared.storage import open_store
from vecten_shared.storage.gcs import GcsStore, open_gcs_store

CLOUD_ROOT = bootstrap.CLOUD_ROOT
PUBLIC_CIDRS = "database_public_cidrs"
ARTIFACTS_BUCKET = "module.environment.google_storage_bucket.artifacts"


def _layout(hosts: Mapping[str, list[str]]) -> str:
    return ", ".join(f"{host} ({' and '.join(runs)})" for host, runs in hosts.items())


def terraform_secrets(components: Iterable[str], warehouse: str) -> set[str]:
    """The secrets the module declares: an apply fails on one that exists already.

    Over an existing warehouse the provisioner's password is the operator's to store.
    """
    platform, mcp = "platform" in components, "mcp" in components
    managed_warehouse = platform and warehouse == "postgres"
    names: set[str] = set()
    if platform:
        names |= {
            "AIRFLOW_DB_PASSWORD",
            "AIRFLOW_FERNET_KEY",
            "AIRFLOW_API_SECRET_KEY",
            "AIRFLOW_JWT_SECRET",
            "AIRFLOW_ADMIN_PASSWORD",
            "AIRFLOW_BASIC_AUTH_PASSWORD",
        }
    if mcp:
        names |= {
            "MCP_STATE_DB_PASSWORD",
            "MCP_GATE_DB_PASSWORD",
            "MCP_SIGNING_KEY",
            "MCP_IMPERSONATOR_PASSWORD",
        }
    if managed_warehouse:
        names.add("LOADER_PASSWORD")
    if managed_warehouse and mcp:
        names.add("MCP_PROVISIONER_PASSWORD")
    return names


class GcpControlPlane(GcpRuntimeProvider):
    """The Google Cloud control plane (`vecten.deploy.control.ControlPlane`)."""

    cloud: str = CLOUD_ROOT
    # The plan account reads every resource's settings, and a secret's value is write-only.
    cloud_only_plans_refresh: bool = True
    admin_grants: tuple[str, ...] = ("cloudsqlsuperuser",)
    # Cloud SQL's deletion protection, which the module sets in prod, refuses a deletion.
    guarded_resources: tuple[str, ...] = ()

    def __init__(self, project_root: Path, env: str):
        super().__init__(project_root, env)
        self.orphaned_volumes: dict[str, list[str]] = {}
        # Values read or written in this process, so no line a VM reports can carry one.
        self._known: set[str] = set()

    def get_secret(self, name: str) -> str:
        value = super().get_secret(name)
        self._known.add(value)
        return value

    def known_values(self) -> set[str]:
        return set(self._known)

    def may_write(self, name: str) -> bool:
        return True

    def _session(self) -> Any:
        return google_clients.session(quota_project=self._project_id())

    def _recorded(self) -> dict[str, str]:
        facts = self.config().environments.get(self.env)
        return facts.cloud_ids if facts else {}

    def cloud_id(self, name: str) -> str:
        """The `cloud_ids` fact `name` that bootstrap recorded; refuses when it is missing."""
        found = self._recorded().get(name)
        if not found:
            raise Failure(
                ExitCode.PREREQUISITE,
                f'vecten.toml: [environments.{self.env}] cloud_ids["{name}"] is not set; run '
                f"`vecten bootstrap --env {self.env}`",
            )
        return found

    def _api(self) -> Api:
        return Api(self.cloud_id("project"), operator=not in_actions())

    def _values(self) -> dict[str, Any]:
        return check_tfvars(self.project_root, self.config(), self.env)

    def check_login(self) -> str:
        """The login as an IAM member, after Google said whose it is."""
        return bootstrap.operator_member()

    def bootstrap_env(
        self,
        env: str,
        repository: str,
        branch: str,
        account: str,
        *,
        subject_prefixes: Sequence[str],
    ) -> CloudBootstrap:
        """The APIs, state bucket, identity pool, accounts and bindings of `env`; CI signs in
        through the pool, so GitHub gets variables only."""
        self._check_env(env)
        values = self._values()
        project = str(values.get("gcp_project") or "")
        target = bootstrap.Target(
            project=self.config().project.name,
            env=env,
            region=str(values["region"]),
            gcp_project=project,
            domain=str(values["domain"]),
            dns_zone=str(values["dns_zone"]),
            dns_zone_project=str(values.get("dns_zone_project") or project),
            branch=branch,
            subject_prefixes=tuple(subject_prefixes),
            components=tuple(values["components"]),
            profile=str(values["profile"]),
            operator=account,
            others={
                other: named
                for other, named in environment_projects(self.project_root).items()
                if other != env
            },
        )
        prepared = bootstrap.prepare(Api(project), target, self._recorded())
        report = dict(prepared.report)
        pending = report.pop("rights_pending", [])
        if pending:
            report["warnings"] = [
                "Google does not yet confirm the deploy account's rights for "
                f"{', '.join(pending)}; wait a few minutes before the first "
                f"`vecten deploy --env {env}`"
            ]
        return CloudBootstrap(
            state_bucket=prepared.state_bucket,
            environment_variables=prepared.environment_variables,
            repository_variables=prepared.repository_variables,
            report=report,
            cloud_ids=prepared.cloud_ids,
        )

    # --- Terraform ---------------------------------------------------------------------------

    def terraform_roots(
        self, env: str, *, cloud_only: bool = False, read_only: bool = False
    ) -> list[TerraformRoot]:
        """The cloud root, then any Snowflake root, whose state sits in the same bucket.

        The cloud root takes what bootstrap recorded as `-var`s, which tfvars must not repeat.
        """
        self._check_env(env)
        root_dir = self.project_root / "deploy" / "terraform" / CLOUD_ROOT
        if not (root_dir / "main.tf").is_file():
            raise Failure(
                ExitCode.CONFIG,
                f"deploy/terraform/{CLOUD_ROOT}/main.tf is missing; run `vecten init --deploy`",
            )
        values = self._values()
        hosts = bootstrap.hosts_of(values["components"], str(values["profile"]))
        self._check_prepared(values, hosts, destroying=read_only)
        accounts = {
            host: dict(
                zip(
                    ("host", "runtime"),
                    (
                        account_email(self.cloud_id("project"), name)
                        for name in gcp_host_accounts(host)
                    ),
                    strict=True,
                )
            )
            for host in hosts
        }
        google = self._google_env()
        roots = [
            TerraformRoot(
                CLOUD_ROOT,
                root_dir,
                bootstrap.state_prefix(env, CLOUD_ROOT),
                root_var_file(env),
                extra_vars=(
                    ("dns_zone_name", self.cloud_id("dns_zone_name")),
                    ("host_accounts", json.dumps(accounts, separators=(",", ":"))),
                ),
                env=google,
            )
        ]
        if cloud_only:
            return roots
        snowflake = snowflake_root(self.project_root, self.config(), env, self, read_only=read_only)
        if snowflake is not None:
            roots.append(
                replace(
                    snowflake,
                    key=bootstrap.state_prefix(env, snowflake.name),
                    env={**google, **(snowflake.env or {})},
                )
            )
        return roots

    def _check_prepared(
        self, values: Mapping[str, Any], hosts: Mapping[str, list[str]], *, destroying: bool
    ) -> None:
        """Refuse tfvars that ask for more than bootstrap prepared: the deploy account can
        neither make a host's accounts nor widen its own right to DNS records.

        A destroy asks for nothing new, but another project would still be the wrong one.
        """
        again = f"run `vecten bootstrap --env {self.env}`, then retry"
        rel = f"deploy/envs/{self.env}.tfvars"
        project = self.cloud_id("project")
        if values.get("gcp_project") != project:
            raise Failure(
                ExitCode.PREREQUISITE,
                f"{rel} names the Google Cloud project {values.get('gcp_project')!r}, and "
                f"bootstrap prepared {project!r}; {again}",
            )
        if destroying:
            return
        # A host's rights follow its components, and the setup host's follow the whole layout.
        prepared = bootstrap.recorded_hosts(self._recorded())
        if prepared != hosts:
            raise Failure(
                ExitCode.PREREQUISITE,
                f"the components and profile in {rel} need the hosts {_layout(hosts)}, and "
                f"bootstrap prepared {_layout(prepared) or 'none'}; {again}",
                details={"hosts": dict(hosts), "prepared": prepared},
            )
        if values["dns_zone"] != self.cloud_id("dns_zone"):
            raise Failure(
                ExitCode.PREREQUISITE,
                f"{rel} sets dns_zone = {values['dns_zone']!r}, and bootstrap prepared "
                f"{self.cloud_id('dns_zone')!r}; {again}",
            )
        zone_project = str(values.get("dns_zone_project") or project)
        place = bootstrap.Place(zone_project, self.cloud_id("dns_zone_name"), str(values["domain"]))
        if place not in bootstrap.recorded_places(self._recorded()):
            raise Failure(
                ExitCode.PREREQUISITE,
                f"bootstrap gave no right to DNS records for {values['domain']}, which {rel} "
                f"names; {again}",
            )

    def _google_env(self) -> dict[str, str]:
        """What the Google provider and the state backend need beyond the login itself."""
        project = self.cloud_id("project")
        env = {"GOOGLE_PROJECT": project}
        if google_clients.is_person(google_clients.credentials()):
            env |= {"USER_PROJECT_OVERRIDE": "true", "GOOGLE_BILLING_PROJECT": project}
        return env

    def backend_config(self, env: str, root: TerraformRoot) -> dict[str, str]:
        return {"bucket": require_bootstrapped(self.config(), env), "prefix": root.key}

    def terraform_env(self) -> dict[str, str]:
        """Nothing: Terraform signs in with the same Google login, never with a secret."""
        return {}

    # --- outputs and the state bucket --------------------------------------------------------

    def _state(self) -> GcsStore:
        return GcsStore(require_bootstrapped(self.config(), self.env), "")

    def _state_url(self, key: str) -> str:
        return f"gs://{require_bootstrapped(self.config(), self.env)}/{key}"

    def outputs_location(self) -> str:
        return self._state_url(outputs_key(self.env))

    def store_outputs(self, raw: dict[str, Any]) -> EnvironmentOutputs:
        outputs = write_outputs(self.project_root, self.env, raw)
        # `outputs()` must not answer from a read of the file this apply replaced.
        self._outputs = outputs
        self._state().put(outputs_key(self.env), outputs_text(outputs).encode("utf-8"))
        return outputs

    def stored_outputs(self) -> EnvironmentOutputs | None:
        body = self._state().get(outputs_key(self.env))
        if body is None:
            return None
        outputs = parse_stored_outputs(body, self.outputs_location(), self.env)
        save_outputs(self.project_root, self.env, outputs)
        self._outputs = outputs
        return outputs

    def forget_outputs(self) -> list[str]:
        """Remove the environment's outputs from the state bucket and the project; returns what
        could not be removed and never raises."""
        left: list[str] = []
        try:
            self._state().delete(outputs_key(self.env))
        except Failure as failure:
            left.append(f"the stored {outputs_key(self.env)} ({failure.message})")
        path = environment_file(self.project_root, self.env)
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            left.append(f"{path} ({type(exc).__name__})")
        self._outputs = None
        return left

    def read_object(self, key: str) -> bytes | None:
        return open_store(self.outputs().bucket).get(key)

    def read_state_object(self, key: str) -> bytes | None:
        return self._state().get(key)

    def state_lock(self, root: TerraformRoot) -> tuple[dict[str, Any], str, str] | None:
        """Who holds `root`'s state, when another run does: the `gcs` backend locks by writing
        `default.tflock` beside the state."""
        key = f"{root.key}/default.tflock"
        body = self._state().get(key)
        if body is None:
            return None
        try:
            record = json.loads(body)
        except ValueError:
            record = None
        lock = self._state_url(key)
        return (record if isinstance(record, dict) else {}), lock, f"delete {lock}"

    # --- around the apply ----------------------------------------------------------------------

    def check_refresh_safe(self) -> None:
        """Nothing to refuse: the admin passwords and the secrets' values are write-only, so no
        refresh reads one."""

    def before_cloud_apply(self) -> None:
        """Nothing to bring in line before the apply."""

    def _instance(self, key: str) -> str:
        return rds_identifier(self.config().project.name, self.env, key)

    def _live_instance(self, api: Api, key: str) -> dict[str, Any]:
        name = self._instance(key)
        found = sql.find_instance(api, name)
        if found is None:
            raise Failure(
                ExitCode.TOOL_FAILED,
                f"the database instance {name} does not exist; run "
                f"`vecten deploy --env {self.env}`",
                details={"instance": name},
            )
        return found

    def _admin_credential(self, instance: PostgresOutput) -> tuple[str, str]:
        """The user name and password in the instance's `SETUP_<KEY>_ADMIN_PASSWORD` secret."""
        name = instance.master_secret
        try:
            raw = self.get_secret(name)
        except Failure as failure:
            if failure.code != ExitCode.PREREQUISITE:
                raise
            raise Failure(
                ExitCode.PREREQUISITE,
                f"the admin secret {name} holds no value; run `vecten deploy --env {self.env}` "
                "again, whose apply writes it",
                details={"secret": name},
            ) from None
        try:
            doc = json.loads(raw)
            user, password = doc["username"], doc["password"]
        except ValueError, KeyError, TypeError:
            user = password = None
        if not (isinstance(user, str) and user and isinstance(password, str) and password):
            raise Failure(
                ExitCode.TOOL_FAILED,
                f"the admin secret {name} is not username/password JSON",
                details={"secret": name},
            )
        self._known.add(password)
        return user, password

    def after_cloud_apply(self, outputs: EnvironmentOutputs) -> None:
        """Refuse a public address tfvars no longer asks for, then set each instance's
        administrator to the password its secret holds.

        The secret is the truth: an apply that stops between the instance and the secret leaves
        them apart, and a restored backup brings its old password back. Every secret is read
        before the first password is set, so a missing one changes no instance.
        """
        api = self._api()
        instances = sorted(outputs.postgres.items())
        if not self._values().get(PUBLIC_CIDRS):
            # Only an explicit false proves the instance private.
            unproven = [
                self._instance(key)
                for key, _ in instances
                if sql.has_public_address(self._live_instance(api, key)) is not False
            ]
            if unproven:
                raise Failure(
                    ExitCode.REFUSED,
                    f"{', '.join(unproven)} may have a public address although "
                    f"deploy/envs/{self.env}.tfvars sets no {PUBLIC_CIDRS}; the apply should "
                    "have removed it, so check the instance in the Google Cloud console",
                    details={"instances": unproven},
                )
        credentials = [(key, self._admin_credential(instance)) for key, instance in instances]
        for key, (user, password) in credentials:
            sql.set_password(api, self._instance(key), user, password)

    def lift_protection(
        self,
        terraform: Any,
        root: TerraformRoot,
        state: list[str],
        *,
        checked: set[str],
        absent: list[str],
    ) -> TerraformRoot:
        """Add `destroying=true` to `root` and apply it to the instances and the bucket that
        still exist, turning deletion protection off and letting the bucket be emptied."""
        root = replace(root, extra_vars=(*root.extra_vars, (DESTROYING_VAR, "true")))
        gone = {key for key in checked if self._instance(key) in absent}
        for key in sorted(postgres_keys(state) - checked):
            if sql.find_instance(self._api(), self._instance(key)) is None:
                gone.add(key)
                absent.append(self._instance(key))
        targets = lift_targets(state, ARTIFACTS_BUCKET, gone)
        if targets:
            apply_update_only(terraform, root, targets)
        return root

    # --- add-admin -----------------------------------------------------------------------------

    def require_admin_access(self) -> None:
        """Refuse unless tfvars opens the instances' public address: Google Cloud's tunnel goes
        over port 22, which stays closed."""
        if not self._values().get(PUBLIC_CIDRS):
            raise Failure(
                ExitCode.REFUSED,
                f"vecten user add-admin reaches the warehouse over its public address, which "
                f"deploy/envs/{self.env}.tfvars does not turn on: set {PUBLIC_CIDRS} to the "
                f'addresses you connect from (for example ["203.0.113.7/32"]), run '
                f"`vecten deploy --env {self.env}`, then retry",
            )

    def master_credential(self, instance: PostgresOutput) -> tuple[str, str]:
        return self._admin_credential(instance)

    @contextmanager
    def admin_connection(
        self, outputs: EnvironmentOutputs, instance: PostgresOutput
    ) -> Generator[dict[str, Any]]:
        """The instance's current public address, checked by the name in its certificate.

        The address is new each time it is turned on, so it is read from Google. The one
        certificate carries the private address's name too, dot at the end included; the name
        resolves nowhere, so libpq gets the address beside it.
        """
        key = next(k for k, known in outputs.postgres.items() if known == instance)
        address = sql.public_address(self._live_instance(self._api(), key))
        if address is None:
            raise Failure(
                ExitCode.REFUSED,
                f"{self._instance(key)} has no public address yet although {PUBLIC_CIDRS} is "
                f"set; run `vecten deploy --env {self.env}`, then retry",
            )
        with sql.ca_file(outputs.region) as bundle:
            yield {
                "host": instance.host,
                "hostaddr": address,
                "port": instance.port,
                "sslmode": "verify-full",
                "sslrootcert": str(bundle),
            }

    def secret_id(self, name: str) -> str:
        return gcp_secret_name(self.config().project.name, self.env, name)

    def put_secret(self, name: str, value: str) -> None:
        """Store a value, creating its secret first unless Terraform creates it."""
        config = self.config()
        declared = terraform_secrets(config.components, config.warehouse.kind)
        # Terraform makes the administrators' secrets too, one per instance.
        if name not in declared and not name.startswith("SETUP_"):
            self._ensure_secret(name)
        self._known.add(value)
        super().put_secret(name, value)

    def _ensure_secret(self, name: str) -> None:
        api = self._api()
        url = f"https://secretmanager.googleapis.com/v1/projects/{api.project}/secrets"
        stored = self.secret_id(name)
        if api.get(f"{url}/{stored}") is None:
            labels = {"vecten_project": self.config().project.name, "vecten_env": self.env}
            replication = {"userManaged": {"replicas": [{"location": self._values()["region"]}]}}
            body = {"replication": replication, "labels": labels}
            api.request("POST", url, body, {"secretId": stored})

    # --- shipping and destroy -------------------------------------------------------------------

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
        """Build and ship one bundle per host, setup host first; stops at the first failure."""
        self._check_env(env)
        shipped: list[str] = []
        self.orphaned_volumes = {}
        metadata = prepare_bundle_metadata(
            project_root,
            config,
            commit,
            with_mcp=any("mcp" in host.components for host in outputs.hosts.values()),
        )
        store = open_gcs_store(outputs.bucket)
        with tempfile.TemporaryDirectory(prefix="vecten-bundles-") as tmp:
            if sources is None:
                # Every source is fetched and checked before any host changes.
                sources = git_extensions.write_sources(project_root, config, Path(tmp) / "sources")
            authorities = ship_mod.postgres_authorities(outputs)
            for host in ship_order(outputs):
                bundle = build_host_bundle(
                    project_root,
                    config,
                    env,
                    outputs,
                    host,
                    commit,
                    Path(tmp),
                    postgres_authorities=authorities,
                    metadata=metadata,
                    sources=sources,
                )
                self.orphaned_volumes[host] = ship_mod.ship_host(
                    store, outputs, self.known_values, host, bundle, commit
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
        """An on-demand backup of each instance, which Google keeps until someone deletes it,
        so there is no expiry to report."""
        return sql.final_backups(
            self._api(),
            self.config().project.name,
            self.env,
            outputs.postgres,
            now,
            on_created=on_created,
            absent=absent,
        )


def register() -> None:
    """Hold the `gcp` slot unless something other than the runtime class already holds it;
    code on the VMs never imports this module, so it keeps the runtime class's guard."""
    current = provider_factory(CLOUD_ROOT)
    if current is None or current is GcpRuntimeProvider:
        register_provider(CLOUD_ROOT, GcpControlPlane)


register()
