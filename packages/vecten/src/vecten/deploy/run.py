"""The deploy commands' bodies: what runs inside GitHub Actions and what the laptop dispatches.

Everything cloud-specific goes through `vecten.deploy.control.ControlPlane`.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from vecten.deploy.bundle import check_commit, head_commit
from vecten.deploy.control import (
    ControlPlane,
    destroy_environment,
    get_control_plane,
    plan_environment,
    provision_environment,
)
from vecten.deploy.expiry import (
    RETIRING_PREFIX,
    VM_KEY_OWNERS,
    expiring_keys,
    renewal_warning,
)
from vecten.deploy.github_env import (
    canonical_repository,
    configured_names,
    default_branch,
    dispatch_and_follow,
    ensure_environment,
    latest_ship,
    oidc_subject_prefixes,
    repository_facts,
    repository_ids,
    set_environment_secrets,
    set_environment_variables,
    set_repository_secrets,
    set_repository_variables,
    set_ship_status,
    ship_context,
    ship_status,
)
from vecten.deploy.guards import (
    in_actions,
    is_bootstrapped,
    is_deployed,
    require_bootstrapped,
    require_commit_on_default_branch,
    require_commit_on_fetched_branch,
    require_deployed,
    require_on_default_branch,
)
from vecten.deploy.promotion import (
    FETCHED,
    CommitFiles,
    fetch_default_branch,
    fetched_commit,
    given_commit,
    mcp_ship_receipt,
    newest_shipped,
    previous_in,
    promoted_tree,
    promotion_order,
    read_commit_files,
    read_fetched_facts,
    remember_mcp_ship,
    require_shipped_by,
    ship_evidence_record,
)
from vecten.deploy.shipping import service_report
from vecten.deploy.snowflake import (
    check_layout,
    deploy_credentials,
    has_snowflake_root,
    identity_pending,
    identity_pending_note,
    owed_ship_record,
    record_layout,
)
from vecten.deploy.snowflake_leftovers import read_leftovers
from vecten.deploy.terraform import PlannedRoot, TerraformRunner, require_terraform
from vecten.deploy.tfvars import check_tfvars
from vecten.github.gh import ToolRunner, get_git, require_gh
from vecten_shared.config import DeploySection, VectenConfig, load_config, save_config
from vecten_shared.declarations import check_settings
from vecten_shared.extension_record import read_record as read_extension_record
from vecten_shared.names import check_env_name
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import recorded_base, shared_base, shared_layout, snowflake_names
from vecten_shared.provider.environment import EnvironmentOutputs, environment_file
from vecten_shared.records import remove_record, write_text_atomic
from vecten_shared.services import check_bindings, limits_per_host

SHIP_WORKFLOW = "deploy-platform.yml"
APPLY_WORKFLOW = "terraform-apply.yml"
RUNBOOK = "docs/runbook.md"
RUNBOOK_PROTECT_SECTION = '"Protect the deploy environment"'
GITHUB_OUTPUT_VAR = "GITHUB_OUTPUT"


GIT_SECRET = "VECTEN_GIT_CREDENTIALS"
GIT_APP_VARIABLE = "VECTEN_GIT_APP_ID"
# The rendered workflows mint an App token only when all of these are set, so the App reaches
# only the repositories named, never every repository it is installed on.
GIT_APP_NAMES = (
    GIT_APP_VARIABLE,
    "VECTEN_GIT_APP_PRIVATE_KEY",
    "VECTEN_GIT_APP_OWNER",
    "VECTEN_GIT_APP_REPOSITORIES",
)


def require_ci_git_credential(
    project_root: Path,
    config: VectenConfig,
    env: str,
    gh: ToolRunner,
    shipped: CommitFiles | None = None,
) -> list[str]:
    """Refuse to dispatch a ship of a private git source that CI holds no credential for; the
    warnings to show when GitHub would not list every name.

    The sources are those of `shipped`, the commit the run ships, else this checkout's. Only
    names are compared: a secret's value cannot be read, and a wrong one fails the ship in CI
    before any host changes."""
    from vecten.git_extensions import registered_sources

    if shipped is None:
        shipped = CommitFiles(config, read_extension_record(project_root) or {})
    private = [
        name
        for name, source in registered_sources(shipped.config, shipped.record).items()
        if not source.origin.public
    ]
    if not private:
        return []
    repository = require_deploy_cloud(config).github_repository
    names, unread = configured_names(gh, project_root, repository, env)
    app_missing = [name for name in GIT_APP_NAMES if name not in names]
    if GIT_SECRET in names:
        if GIT_APP_VARIABLE in names and app_missing:
            return [
                f"the GitHub App for git sources lacks {', '.join(app_missing)}, so CI "
                f"fetches with {GIT_SECRET} alone"
            ]
        return []
    if GIT_APP_VARIABLE in names and not app_missing:
        return []
    if unread:
        # CI refuses a missing credential itself, before any host changes.
        return [
            f"{', '.join(unread)} needs admin rights on {repository}, so whether CI holds "
            f"{GIT_SECRET} or a GitHub App for {', '.join(private)} was not checked"
        ]
    if GIT_APP_VARIABLE in names:
        raise Failure(
            ExitCode.PREREQUISITE,
            f"{', '.join(private)} comes from a private git repository, and {repository} sets "
            f"{GIT_APP_VARIABLE} for it but lacks {', '.join(app_missing)}; set them, as "
            "docs/extensions-private-git.md describes",
        )
    raise Failure(
        ExitCode.PREREQUISITE,
        f"{', '.join(private)} comes from a private git repository, and CI fetches it on every "
        f"ship, but {repository} and its environment {env} have neither the secret "
        f"{GIT_SECRET} nor the variable {GIT_APP_VARIABLE}; set {GIT_SECRET} "
        f"(`gh secret set {GIT_SECRET} --env {env}`), or a GitHub App with "
        f"{', '.join(GIT_APP_NAMES)}, as docs/extensions-private-git.md describes",
    )


def check_facts(config: VectenConfig, env: str) -> dict[str, bool]:
    return {"bootstrapped": is_bootstrapped(config, env), "deployed": is_deployed(config, env)}


def export_facts(found: Mapping[str, bool | str]) -> None:
    """Append a `name=value` line per fact to the step's output file when Actions provides
    one: `true` or `false` for a flag, the text itself for a name such as `env`."""
    path = os.environ.get(GITHUB_OUTPUT_VAR)
    if not path:
        return
    # The runner reads this file after the step ends, and earlier commands in the same step
    # may have written their own lines to it, so it is appended to, never replaced.
    with open(path, "a", encoding="utf-8") as handle:
        for name, value in found.items():
            text = value if isinstance(value, str) else ("true" if value else "false")
            handle.write(f"{name}={text}\n")


def require_deploy_cloud(config: VectenConfig) -> DeploySection:
    """The project's deploy answers, refusing a project without a deploy layer."""
    if config.deploy is None:
        raise Failure(
            ExitCode.REFUSED, "this project has no deploy layer; run `vecten init --deploy` first"
        )
    return config.deploy


def control_plane(config: VectenConfig, project_root: Path, env: str) -> ControlPlane:
    """The control plane of the project's cloud, refusing a cloud this release cannot deploy."""
    return get_control_plane(require_deploy_cloud(config).cloud, project_root, env)


def fetch_outputs(plane: ControlPlane) -> EnvironmentOutputs:
    """Read the outputs `deploy` stored in the state store and write them into the project."""
    outputs = plane.stored_outputs()
    if outputs is None:
        raise Failure(
            ExitCode.PREREQUISITE,
            f"{plane.outputs_location()} does not exist; run `vecten deploy --env {plane.env}`",
        )
    return outputs


def current_outputs(plane: ControlPlane) -> EnvironmentOutputs | None:
    """The environment's outputs: the state store's copy, which every apply rewrites, else
    the project's file; None when neither exists."""
    outputs = plane.stored_outputs()
    if outputs is None and environment_file(plane.project_root, plane.env).is_file():
        outputs = plane.outputs()
    return outputs


def bootstrap_env(project_root: Path, env: str, *, gh: ToolRunner) -> dict:
    """Prepare `env` for CI from the laptop: the cloud's state store and CI identities, then
    the GitHub environment, its variables and secrets.

    Every check that needs no cloud write runs first, `gh` and the repository lookup
    included, so a refusal leaves the cloud untouched. The fact is recorded only after the
    GitHub variables are set, because the workflows read them and `next` stops offering
    bootstrap once the fact is true.
    """
    check_env_name(env)
    config = load_config(project_root)
    deploy = require_deploy_cloud(config)
    plane = get_control_plane(deploy.cloud, project_root, env)
    configured = deploy.github_repository
    values = check_tfvars(project_root, config, env)
    if values["github_repository"] != configured:
        raise Failure(
            ExitCode.CONFIG,
            f"deploy/envs/{env}.tfvars sets github_repository = "
            f"{values['github_repository']!r}; vecten.toml says {configured!r}",
        )
    account = plane.check_login()
    require_gh(gh, project_root)
    found_name, branch = repository_facts(gh, project_root, configured)
    repository = canonical_repository(configured, found_name)
    prefixes = oidc_subject_prefixes(repository, *repository_ids(gh, project_root, repository))
    prepared = plane.bootstrap_env(env, repository, branch, account, subject_prefixes=prefixes)
    env_variables = prepared.environment_variables
    repo_variables = prepared.repository_variables
    branch_policy = ensure_environment(gh, repository, env, branch, cwd=project_root)
    set_environment_variables(gh, repository, env, env_variables, cwd=project_root)
    set_environment_secrets(gh, repository, env, prepared.environment_secrets, cwd=project_root)
    set_repository_variables(gh, repository, repo_variables, cwd=project_root)
    set_repository_secrets(gh, repository, prepared.repository_secrets, cwd=project_root)
    facts = config.environments[env]
    facts.bootstrapped = True
    facts.state_bucket = prepared.state_bucket
    if prepared.cloud_ids is not None:
        facts.cloud_ids = dict(prepared.cloud_ids)
    save_config(project_root, config)
    warnings = list(prepared.report.get("warnings", []))
    data = {
        "env": env,
        "repository": repository,
        "state_bucket": prepared.state_bucket,
        **prepared.report,
        "environment_branch_policy": branch_policy,
        "environment_variables": list(env_variables),
        "repository_variables": list(repo_variables),
    }
    unprotected = {
        "unavailable": "this repository's plan offers no deployment branch policies",
        "unrestricted": "it existed without a deployment branch restriction, and vecten never "
        "changes an existing environment",
    }
    if branch_policy in unprotected:
        warnings.append(
            f"GitHub environment {env} accepts deployments from any branch: "
            f"{unprotected[branch_policy]}. Protect it by hand; see "
            f"{RUNBOOK} ({RUNBOOK_PROTECT_SECTION})"
        )
    if warnings:
        data["warnings"] = warnings
    if repository != configured and prepared.repository_use:
        data["repository_note"] = (
            f"GitHub spells the repository {repository!r}; vecten.toml says {configured!r}. "
            f"The {prepared.repository_use} uses {repository!r}"
        )
    return data


def plan_path(project_root: Path, env: str) -> Path:
    return project_root / ".vecten" / "plans" / f"{env}.txt"


def write_plan_text(project_root: Path, env: str, plans: list[PlannedRoot]) -> Path:
    """Write the human-readable plan of every root, in plan order, to `plan_path`."""
    sections = []
    for planned in plans:
        sections.extend(f"Warning: {warning}\n" for warning in planned.warnings)
        where = planned.root.root_dir.relative_to(project_root).as_posix()
        sections.append(f"Terraform root {where}:\n\n{planned.text.rstrip()}\n")
    path = plan_path(project_root, env)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, "\n".join(sections))
    return path


def _plan_only(
    plane: ControlPlane,
    project_root: Path,
    env: str,
    terraform: TerraformRunner,
    *,
    cloud_only: bool,
) -> dict:
    require_terraform(terraform)
    if not in_actions():
        # The laptop plans with the human's own login; a missing or expired one is refused
        # here rather than surfacing as a Terraform backend error.
        plane.check_login()
    with tempfile.TemporaryDirectory(prefix="vecten-plan-") as tmp:
        plans = plan_environment(plane, env, terraform, Path(tmp), cloud_only=cloud_only)
        path = write_plan_text(project_root, env, plans)
        warnings = [warning for plan in plans for warning in plan.warnings]
    return {
        "env": env,
        "plan_only": True,
        "dispatched": False,
        "roots": [p.root.name for p in plans],
        "plan_file": str(path),
        **({"warnings": warnings} if warnings else {}),
    }


def deploy_env(
    project_root: Path,
    env: str,
    *,
    plan_only: bool,
    check: bool,
    gh: ToolRunner | None,
    git: ToolRunner,
    terraform: TerraformRunner,
    cloud_only: bool = False,
    commit: str | None = None,
) -> dict:
    """Inside Actions, plan and apply the environment's roots, then ship every host; on the
    laptop, dispatch the apply workflow, follow it and record the commit it deployed.

    An environment after the first in the promotion order deploys a commit the environment
    before it shipped: `commit`, else the newest one. `cloud_only` plans the cloud root alone,
    for the pull-request plan, whose role reads no deploy-scope secret. Every refusal that
    needs no cloud runs before the first Terraform call or dispatch.
    """
    check_env_name(env)
    if cloud_only and (check or not plan_only):
        # An apply that skipped the Snowflake root would leave the environment half deployed.
        raise Failure(
            ExitCode.USAGE,
            "--cloud-only plans the cloud root alone; use it with --plan-only and without --check",
        )
    if commit is not None and (check or plan_only):
        raise Failure(
            ExitCode.USAGE,
            "--commit names what a deploy applies; use it without --plan-only and --check",
        )
    if in_actions() and not (check or plan_only):
        return _deploy_in_actions(
            project_root, env, gh=gh, git=git, terraform=terraform, ref=commit
        )
    config = load_config(project_root)
    if check:
        found = check_facts(config, env)
        export_facts(found)
        return found
    deploy = require_deploy_cloud(config)
    promotion_order(project_root, config)
    plane = get_control_plane(deploy.cloud, project_root, env)
    # Before the tfvars, whose account rules follow from the layout this refusal settles.
    check_layout(project_root, config, env)
    check_tfvars(project_root, config, env)
    require_bootstrapped(config, env)
    data = _deploy(
        plane,
        project_root,
        config,
        env,
        plan_only,
        gh,
        git,
        terraform,
        cloud_only=cloud_only,
        commit=commit,
    )
    return _with_renewal_warning(data, config, env)


def _with_renewal_warning(data: dict, config: VectenConfig, env: str) -> dict:
    # An expiring key is warned of, never refused: the deploy that warns still works.
    expiring = expiring_keys(config.environments.get(env), datetime.now(UTC))
    if expiring:
        data["warnings"] = [*data.get("warnings", []), renewal_warning(env, expiring)]
    return data


def _promoted_for_dispatch(
    gh: ToolRunner,
    git: ToolRunner,
    project_root: Path,
    config: VectenConfig,
    env: str,
    branch: str,
    ref: str | None,
) -> str | None:
    """The commit a laptop dispatch names for `env`, or None for the default branch's head.

    Only an environment after the first in the promotion order names one: `ref` when the
    environment before it shipped it, else the newest commit that environment shipped.
    """
    previous = config.promoted_from(env)
    if previous is None:
        if ref is not None:
            raise Failure(
                ExitCode.USAGE,
                f"--commit names a commit for an environment after the first in [deploy] "
                f"promotion; {env} deploys the default branch's head",
            )
        return None
    repository = require_deploy_cloud(config).github_repository
    if ref is None:
        return newest_shipped(gh, project_root, repository, branch, previous)
    commit = given_commit(git, project_root, ref)
    require_shipped_by(gh, project_root, repository, commit, env, previous)
    return commit


def _deploy(
    plane: ControlPlane,
    project_root: Path,
    config: VectenConfig,
    env: str,
    plan_only: bool,
    gh: ToolRunner | None,
    git: ToolRunner,
    terraform: TerraformRunner,
    *,
    cloud_only: bool,
    commit: str | None,
) -> dict:
    deploy = require_deploy_cloud(config)
    if plan_only:
        return _plan_only(plane, project_root, env, terraform, cloud_only=cloud_only)
    if not in_actions():
        if gh is None:
            raise Failure(ExitCode.INTERNAL, "dispatching the apply workflow needs the gh runner")
        branch = require_on_default_branch(project_root, deploy.github_repository, gh, git)
        promoted = _promoted_for_dispatch(gh, git, project_root, config, env, branch, commit)
        # CI reads the facts from the fetched head, which this checkout may trail.
        head_facts = read_fetched_facts(git, project_root).environments
        # The run deploys the promoted commit, else that head.
        shipped = read_commit_files(git, project_root, promoted or FETCHED, head_facts)
        warnings = require_ci_git_credential(project_root, config, env, gh, shipped)
        # The run names the objects by the vecten.toml it deploys, under the base the head
        # records for the environment if it records one.
        named = shipped.config
        layout = (
            (shared_layout(named, env), recorded_base(named, env) or shared_base(named))
            if has_snowflake_root(named)
            else None
        )
        command = f"vecten deploy --env {env}" + (f" --commit {promoted}" if promoted else "")
        followed = dispatch_and_follow(
            project_root,
            APPLY_WORKFLOW,
            env,
            gh,
            git,
            commit=promoted,
            after_success=f"After success, `{command}` dispatches a new apply and records its "
            "deployed commit in vecten.toml when it succeeds. Watching with gh alone leaves the "
            "local deploy record unchanged.",
        )
        try:
            deployed = check_commit(promoted or followed["head_sha"])
        except Failure:
            # `next` and the workflow gates read any non-empty value as deployed.
            raise Failure(
                ExitCode.TOOL_FAILED,
                f"{APPLY_WORKFLOW} run {followed['run_id']} succeeded but GitHub named no head "
                f"commit, so deployed_commit was not recorded: {followed['url']}",
            ) from None
        # The run took minutes; vecten.toml is read again so edits made meanwhile survive.
        recorded = load_config(project_root)
        facts = recorded.environments[env]
        facts.deployed_commit = deployed
        if layout is not None:
            record_layout(recorded, env, *layout)
        # A deploy hands every VM its current key and waits for the acknowledgement, so no VM
        # key is waiting any more; bootstrap deletes the old keys on its next run.
        facts.cloud_ids = {
            key: value
            for key, value in facts.cloud_ids.items()
            if key not in {f"{RETIRING_PREFIX}{host}" for host in VM_KEY_OWNERS}
        }
        save_config(project_root, recorded)
        result = {
            "env": env,
            "plan_only": False,
            "dispatched": True,
            **followed,
            "deployed_commit": deployed,
        }
        if identity_pending(recorded, env):
            result["ship_skipped"] = identity_pending_note(recorded, env)
        # The run read the facts of the fetched head, which settle whether it shipped.
        if not identity_pending(recorded.model_copy(update={"environments": head_facts}), env):
            remove_record(project_root, owed_ship_record(env))
        if warnings:
            result["warnings"] = warnings
        return result
    raise Failure(ExitCode.INTERNAL, "a deploy inside GitHub Actions runs _deploy_in_actions")


def _deploy_in_actions(
    project_root: Path,
    env: str,
    *,
    gh: ToolRunner | None,
    git: ToolRunner,
    terraform: TerraformRunner,
    ref: str | None,
) -> dict:
    """Apply the roots and ship every host of `env` from the commit `ref` names, else the
    checked-out one; every refusal comes before the first Terraform call."""
    from vecten import git_extensions

    with (
        actions_view(gh, git, project_root, ref) as view,
        tempfile.TemporaryDirectory(prefix="vecten-sources-") as fetched,
    ):
        config, tree = view.config, view.root
        deploy = require_deploy_cloud(config)
        plane = get_control_plane(deploy.cloud, tree, env)
        # Before the tfvars, whose account rules follow from the layout this refusal settles.
        check_layout(tree, config, env)
        check_tfvars(tree, config, env)
        require_bootstrapped(config, env)
        if tree != project_root or config.consumer_skills:
            record = read_extension_record(tree) or {}
            check_settings(config, record, env)
            check_bindings(config, record)
        require_terraform(terraform)
        require_promotable(gh, git, project_root, view, env)
        ships = not identity_pending(config, env)
        # A credential or a hash that fails the ship fails it here, before Terraform changes
        # anything.
        sources = (
            git_extensions.write_sources(tree, config, Path(fetched) / "sources") if ships else {}
        )
        provisioned = provision_environment(plane, env, terraform)
        outputs = EnvironmentOutputs.model_validate(provisioned["outputs"])
        # CI never writes vecten.toml: the laptop that dispatched this run records the commit.
        data: dict = {
            "env": env,
            "plan_only": False,
            "dispatched": False,
            "roots": provisioned["roots"],
            "commit": view.commit,
        }
        warnings = [*view.warnings, *provisioned.get("warnings", [])]
        if not ships:
            data = {**data, "hosts": [], "ship_skipped": identity_pending_note(config, env)}
        else:
            hosts, recorded = recorded_ship(
                gh,
                project_root,
                deploy.github_repository,
                env,
                view.commit,
                lambda: plane.ship_hosts(tree, config, env, outputs, view.commit, sources=sources),
                required=env in view.order[:-1],
                receipt=mcp_ship_receipt(config, env) if env in view.order[1:] else None,
            )
            warnings += recorded
            data = {**data, "hosts": hosts, **_services_after_ship(plane, tree, config, outputs)}
    if warnings:
        data["warnings"] = warnings
    return _with_renewal_warning(data, config, env)


def _services_after_ship(
    plane: ControlPlane, project_root: Path, config: VectenConfig, outputs: EnvironmentOutputs
) -> dict:
    """What the ship found about services: their states, the routes waiting for a deploy and
    the volumes of services each host no longer runs."""
    report = service_report(config, read_extension_record(project_root) or {}, outputs)
    orphaned = {host: names for host, names in plane.orphaned_volumes.items() if names}
    return {**report, "orphaned_volumes": orphaned} if orphaned else report


def _run_url() -> str | None:
    """The Actions run this process belongs to, from the variables every job carries."""
    parts = [os.environ.get(k) for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")]
    return "{}/{}/actions/runs/{}".format(*parts) if all(parts) else None


def recorded_ship[Shipped](
    gh: ToolRunner | None,
    project_root: Path,
    repository: str,
    env: str,
    commit: str,
    ship: Callable[[], Shipped],
    *,
    required: bool,
    receipt: str | None = None,
) -> tuple[Shipped, list[str]]:
    """Run `ship` between a `pending` and a final `vecten/ship/<env>` status on `commit`;
    what `ship` returned, and a warning for every status that could not be read or set.

    A promotion trusts only `success`, so when a later environment promotes from `env`
    (`required`), a status that cannot be read or set to `pending` stops the ship before any
    host changes, and one left `pending` never counts as shipped. Nothing promotes from the
    last environment of the order, so there a GitHub outage costs only the record.

    GitHub keeps one status per commit and context, and the environment's last ship is the
    commit whose `success` was set last. A commit that already carries `success` therefore
    keeps it, with its time, until this ship succeeds: hosts that fail a ship keep or restore
    their previous bundle, which is that commit's when the environment runs it, and a later
    commit's otherwise, whose `success` is then the later one.
    """
    if gh is None:
        raise Failure(ExitCode.INTERNAL, "recording a ship's commit status needs the gh runner")
    url = _run_url()
    warnings: list[str] = []
    context = ship_context(env)

    def record(state: str) -> None:
        try:
            set_ship_status(
                gh,
                project_root,
                repository,
                commit,
                env,
                state,
                target_url=url,
                receipt=receipt if state == "success" else None,
            )
        except Failure as exc:
            if required:
                raise
            warnings.append(
                f"the {context} status of {commit[:8]} could not be set to {state}: {exc.message}"
            )

    try:
        shipped_before = ship_status(gh, project_root, repository, commit, env) == "success"
    except Failure as exc:
        if required:
            raise
        warnings.append(f"the {context} status of {commit[:8]} could not be read: {exc.message}")
        shipped_before = False
    if not shipped_before:
        record("pending")
    try:
        shipped = ship()
    except Exception as exc:
        if shipped_before:
            if isinstance(exc, Failure):
                exc.message += f"; {commit[:8]} keeps the {context} success an earlier ship set"
            raise
        try:
            set_ship_status(gh, project_root, repository, commit, env, "failure", target_url=url)
        except Failure as status:
            if isinstance(exc, Failure):
                exc.message += (
                    f"; the {context} status of {commit[:8]} stays pending: {status.message}"
                )
        raise
    record("success")
    return shipped, warnings


@dataclass
class ActionsView:
    """What a run inside Actions ships: the checkout to read content, tfvars and roots from,
    its configuration with the head's facts, the head's promotion order, the commit, and the
    default branch with the head it was fetched at."""

    root: Path
    config: VectenConfig
    order: tuple[str, ...]
    commit: str
    branch: str
    head: str
    warnings: list[str] = field(default_factory=list)


def workflow_repository() -> str:
    """The repository the workflow runs in. The checkout's `vecten.toml` is the shipped ref's,
    which anyone who can push a branch or tag writes."""
    repository = os.environ.get("GITHUB_REPOSITORY")
    if not repository:
        raise Failure(ExitCode.PREREQUISITE, "GITHUB_REPOSITORY is not set; run this in Actions")
    return repository


@contextmanager
def actions_view(
    gh: ToolRunner | None, git: ToolRunner, project_root: Path, ref: str | None
) -> Generator[ActionsView]:
    """The commit `ref` names, else the checked-out one, with the promotion order and the
    environment facts of the remote default branch's head, fetched here.

    A run may check out another commit than that head: a re-run checks out the commit its
    first attempt ran, and a dispatch on another ref checks out that ref. Their `vecten.toml`
    can predate the order or the facts, which only the head holds. The commit pins the CLI
    that runs, possibly older than the one that wrote the head's `vecten.toml`, so of the head
    only the order and the facts are read, leniently. The checkout is read as it stands only
    when it is both the commit and the head.
    """
    if gh is None:
        raise Failure(ExitCode.INTERNAL, "reading the default branch's head needs the gh runner")
    checked_out = head_commit(git, project_root)
    commit = checked_out if ref is None else given_commit(git, project_root, ref)
    # Inside Actions GH_TOKEN authenticates gh; there is no login to check.
    branch = default_branch(gh, project_root, workflow_repository())
    fetch_default_branch(git, project_root, branch)
    head = fetched_commit(git, project_root)
    if commit == checked_out == head:
        config = load_config(project_root)
        order = promotion_order(project_root, config)
        yield ActionsView(project_root, config, order, commit, branch, head)
        return
    found = read_fetched_facts(git, project_root)
    with promoted_tree(git, project_root, commit, found.environments) as tree:
        config = load_config(tree)
        yield ActionsView(tree, config, found.order, commit, branch, head, found.warnings)


def require_promotable(
    gh: ToolRunner | None, git: ToolRunner, project_root: Path, view: ActionsView, env: str
) -> None:
    """Refuse a commit the remote default branch does not hold, whatever ref the run checked
    out, and, for an environment after the first in the order, one the environment before it
    did not ship."""
    require_commit_on_fetched_branch(project_root, git, view.branch, view.commit, view.head)
    previous = previous_in(view.order, env)
    if previous is not None:
        if gh is None:
            raise Failure(ExitCode.INTERNAL, "checking a promoted commit needs the gh runner")
        repository = require_deploy_cloud(view.config).github_repository
        require_shipped_by(gh, project_root, repository, view.commit, env, previous)


def _refuse_later_environment_from_the_laptop(config: VectenConfig, env: str) -> None:
    previous = config.promoted_from(env)
    if previous is not None:
        raise Failure(
            ExitCode.REFUSED,
            f"{env} ships only a commit {previous} shipped; run `vecten promote --env {env}`",
        )


def ship_env(
    project_root: Path,
    env: str | None,
    *,
    gh: ToolRunner | None,
    git: ToolRunner,
    check: bool,
    commit: str | None = None,
) -> dict:
    """Inside Actions, ship `commit` (the checked-out one by default) to every host of `env`;
    on the laptop, dispatch the ship workflow for the default branch's head and follow it.

    Without `env`, only `check` runs, for the first environment of the promotion order: the
    gate of the ship workflow a push starts.
    """
    if env is None and not check:
        raise Failure(ExitCode.USAGE, "ship needs --env <env>")
    if check and commit is not None:
        raise Failure(
            ExitCode.USAGE,
            "--check reports facts from vecten.toml and ships nothing; drop --commit",
        )
    if env is not None and not check and in_actions():
        check_env_name(env)
        return _ship_in_actions(project_root, env, gh=gh, git=git, ref=commit)
    config = load_config(project_root)
    gate = env is None
    if env is None:
        env = promotion_order(project_root, config)[0]
    check_env_name(env)
    # The settings this commit would ship are checked before any host or cloud is touched.
    check_settings(config, read_extension_record(project_root) or {}, env)
    check_bindings(config, read_extension_record(project_root) or {})
    # Deploy's refusal of a changed Snowflake layout or base also holds here, before the
    # check, so the ship workflow's gate refuses before any host is reached.
    check_layout(project_root, config, env)
    if check:
        found: dict = check_facts(config, env)
        if gate:
            found = {"env": env, **found}
        export_facts(found)
        limits = limits_per_host(config, read_extension_record(project_root) or {})
        return {**found, "service_limits": limits} if limits else found
    promotion_order(project_root, config)
    _refuse_later_environment_from_the_laptop(config, env)
    if commit is not None:
        raise Failure(
            ExitCode.USAGE,
            "--commit ships a given commit inside GitHub Actions only; from the laptop, "
            "ship dispatches the default branch's head",
        )
    control_plane(config, project_root, env)
    require_deployed(config, env)
    if identity_pending(config, env):
        raise Failure(ExitCode.PREREQUISITE, identity_pending_note(config, env))
    if gh is None:
        raise Failure(ExitCode.INTERNAL, "dispatching the ship workflow needs the gh runner")
    warnings = require_ci_git_credential(project_root, config, env, gh)
    followed = dispatch_and_follow(project_root, SHIP_WORKFLOW, env, gh, git)
    result = {"env": env, "dispatched": True, **followed}
    return {**result, "warnings": warnings} if warnings else result


def _ship_in_actions(
    project_root: Path, env: str, *, gh: ToolRunner | None, git: ToolRunner, ref: str | None
) -> dict:
    with actions_view(gh, git, project_root, ref) as view:
        config, tree = view.config, view.root
        record = read_extension_record(tree) or {}
        # The settings this commit would ship are checked before any host or cloud is touched.
        check_settings(config, record, env)
        check_bindings(config, record)
        # Deploy's refusal of a changed Snowflake layout or base also holds here.
        check_layout(tree, config, env)
        plane = control_plane(config, tree, env)
        require_deployed(config, env)
        require_bootstrapped(config, env)
        require_promotable(gh, git, project_root, view, env)
        data: dict = {"env": env, "dispatched": False, "commit": view.commit}
        warnings = list(view.warnings)
        # A ship workflow runs on every push, the first deploy's own included; inside Actions
        # it finishes green with nothing shipped, so the push that records the confirmation
        # ships.
        if identity_pending(config, env):
            data = {**data, "hosts": [], "ship_skipped": identity_pending_note(config, env)}
        else:
            outputs = fetch_outputs(plane)
            hosts, recorded = recorded_ship(
                gh,
                project_root,
                require_deploy_cloud(config).github_repository,
                env,
                view.commit,
                lambda: plane.ship_hosts(tree, config, env, outputs, view.commit),
                required=env in view.order[:-1],
                receipt=mcp_ship_receipt(config, env) if env in view.order[1:] else None,
            )
            warnings += recorded
            data = {**data, "hosts": hosts, **_services_after_ship(plane, tree, config, outputs)}
    if warnings:
        data["warnings"] = warnings
    return data


def _promoted_from(config: VectenConfig, project_root: Path, env: str) -> str:
    """The environment `env` promotes from, refusing one first in the order or outside it."""
    order = promotion_order(project_root, config)
    if env not in order:
        raise Failure(
            ExitCode.REFUSED,
            f"{env} is not in [deploy] promotion ({', '.join(order)}); deploy.promotion lists "
            "the environments that promote, and one outside it ships with "
            f"`vecten ship --env {env}`",
        )
    previous = config.promoted_from(env)
    if previous is None:
        raise Failure(
            ExitCode.REFUSED,
            f"{env} is the first environment of the promotion order; a push to the default "
            f"branch ships {env}, and nothing promotes to it",
        )
    return previous


def _require_identity_pushed(
    git: ToolRunner, project_root: Path, config: VectenConfig, env: str, branch: str
) -> None:
    """Refuse while the confirmation of `env`'s identity is on this checkout alone: the run
    reads the environment facts from the fetched default branch, and without it there the run
    finishes green with no host shipped."""
    if not (has_snowflake_root(config) and config.has("mcp")):
        return
    head = config.model_copy(
        update={"environments": read_fetched_facts(git, project_root).environments}
    )
    if identity_pending(head, env):
        raise Failure(
            ExitCode.PREREQUISITE,
            f"the confirmation that {env}'s MCP identity is set up is not on {branch} yet, and "
            "the promotion reads it there; push it with `vecten github push`, then promote",
        )


def promote_env(
    project_root: Path, env: str, *, gh: ToolRunner, git: ToolRunner, commit: str | None
) -> dict:
    """Dispatch the ship workflow for `env` with a commit the environment before it shipped:
    `commit`, else the newest one; follow the run and report it.

    Every refusal comes before the dispatch, and a refused commit dispatches nothing.
    """
    check_env_name(env)
    config = load_config(project_root)
    deploy = require_deploy_cloud(config)
    previous = _promoted_from(config, project_root, env)
    require_deployed(config, env)
    if identity_pending(config, env):
        raise Failure(ExitCode.PREREQUISITE, identity_pending_note(config, env))
    require_gh(gh, project_root)
    repository = deploy.github_repository
    branch = default_branch(gh, project_root, repository)
    # The promoted commit is on the default branch, which this checkout may trail.
    warnings = []
    fetched = True
    if commit is None:
        # GitHub names the commit; its files are read from this checkout's objects, which
        # may hold it already.
        try:
            fetch_default_branch(git, project_root, branch)
        except Failure as exc:
            fetched = False
            warnings.append(f"{exc.message}; promote reads the commit from this checkout")
    else:
        fetch_default_branch(git, project_root, branch)
    if fetched:
        _require_identity_pushed(git, project_root, config, env, branch)
    if commit is None:
        promoted = newest_shipped(gh, project_root, repository, branch, previous)
    else:
        promoted = given_commit(git, project_root, commit)
        require_commit_on_default_branch(project_root, git, branch, promoted)
        require_shipped_by(gh, project_root, repository, promoted, env, previous)
    # The run ships the promoted commit's git sources, which CI fetches as a ship's own.
    shipped = read_commit_files(git, project_root, promoted, config.environments)
    warnings += require_ci_git_credential(project_root, config, env, gh, shipped)
    followed = dispatch_and_follow(
        project_root,
        SHIP_WORKFLOW,
        env,
        gh,
        git,
        commit=promoted,
        after_success=f"After success, check `vecten promote --status`. If the local ship record "
        f"is still owed, `vecten promote --env {env} --commit {promoted}` dispatches a new ship "
        "and updates the local record on success.",
    )
    # Only a fetched default branch shows the run read the identity's confirmation; without
    # it, the run may have finished green with no host shipped.
    if fetched:
        remove_record(project_root, owed_ship_record(env))
        if config.has("mcp"):
            try:
                recent = latest_ship(gh, project_root, repository, branch, env)
                remember_mcp_ship(project_root, load_config(project_root), env, recent, git)
            except Failure, OSError:
                warnings.append("Run vecten promote --status to verify the MCP settings shipped.")
    result = {"env": env, "promotes_from": previous, "dispatched": True, **followed}
    return {**result, "warnings": warnings} if warnings else result


def promotion_status(project_root: Path, *, gh: ToolRunner) -> dict:
    """Each environment of the order with the commit it shipped last, and whether the
    environment before it shipped last a different one, which a promotion would bring."""
    config = load_config(project_root)
    repository = require_deploy_cloud(config).github_repository
    order = promotion_order(project_root, config)
    require_gh(gh, project_root)
    branch = default_branch(gh, project_root, repository)
    found = {env: latest_ship(gh, project_root, repository, branch, env) for env in order}
    listed = []
    for env in order:
        previous = config.promoted_from(env)
        mine, theirs = found[env], found.get(previous) if previous else None
        remember_mcp_ship(project_root, config, env, mine, get_git())
        # Behind: the environment before it runs a commit this one has not been given.
        behind = theirs is not None and (mine is None or theirs[0] != mine[0])
        listed.append(
            {
                "env": env,
                "promotes_from": previous,
                "commit": mine[0] if mine else None,
                "behind": behind,
            }
        )
    return {"order": list(order), "branch": branch, "environments": listed}


def _confirmed(env: str, confirm: str | None, prompt: Callable[[], str] | None) -> None:
    """Refuse unless the environment's name comes back, from `--confirm` or typed at `prompt`."""
    if confirm is None:
        if prompt is None:
            raise Failure(
                ExitCode.USAGE,
                f"destroy asks you to type the environment's name; with --json or without a "
                f"terminal, pass --confirm {env}",
            )
        confirm = prompt().strip()
    if confirm != env:
        raise Failure(
            ExitCode.REFUSED,
            f"the confirmation {confirm!r} does not name environment {env!r}; nothing was "
            "destroyed",
        )


def destroy_env(
    project_root: Path,
    env: str,
    *,
    confirm: str | None,
    delete_data: str | None,
    prompt: Callable[[], str] | None,
    terraform: TerraformRunner,
    notify: Callable[[str], None] | None = None,
    now: datetime | None = None,
) -> dict:
    """Snapshot every Postgres instance, lift deletion protection and destroy the environment.

    The confirmation is the environment's name, from `confirm` or typed at `prompt` (None
    when stdin is no terminal); `delete_data` must name it too, and then no snapshot is taken
    and a Snowflake root is destroyed as well. The state store and the secrets stay. Every
    refusal that needs no cloud runs before the prompt, and the prompt before any cloud call.
    """
    check_env_name(env)
    if delete_data is not None and delete_data != env:
        raise Failure(
            ExitCode.USAGE,
            f"--delete-data must name the environment being destroyed ({env}), not {delete_data!r}",
        )
    if in_actions() and confirm is None:
        raise Failure(
            ExitCode.REFUSED,
            f"destroy runs from the laptop; inside GitHub Actions it needs --confirm {env}",
        )
    config = load_config(project_root)
    plane = control_plane(config, project_root, env)
    values = check_tfvars(project_root, config, env)
    state_bucket = require_bootstrapped(config, env)
    _confirmed(env, confirm, prompt)
    require_terraform(terraform)
    if not in_actions():
        # A missing or expired login is refused here rather than as a Terraform backend error.
        plane.check_login()
    outputs = current_outputs(plane)
    if outputs is None and delete_data is None:
        raise Failure(
            ExitCode.PREREQUISITE,
            f"environment {env!r} has no stored outputs, so destroy cannot tell which "
            f"databases to snapshot; if they hold nothing to keep, rerun with "
            f"--delete-data {env}",
        )
    kept = _shared_leftovers(plane, config, env, values, delete_data=delete_data is not None)
    done = destroy_environment(
        plane,
        env,
        terraform,
        delete_data=delete_data is not None,
        outputs=outputs,
        notify=notify,
        now=now,
    )
    # The infrastructure is gone at this point, so a failed clean-up is reported, not raised.
    left = plane.forget_outputs()
    # CI never writes vecten.toml.
    recorded_here = not in_actions()
    cleared: list[str] = []
    if recorded_here:
        from vecten.mcp_client import login_record
        from vecten.password_links import record_name
        from vecten_shared.records import remove_record

        # The run took minutes, so the file is read again and edits made meanwhile survive.
        recorded = load_config(project_root)
        facts = recorded.environments[env]
        if delete_data is not None:
            # The database and every object Terraform named are gone, so a new deploy of
            # the environment takes the project's setting afresh.
            facts.snowflake_shared_account = None
            facts.snowflake_base = None
        elif has_snowflake_root(recorded):
            # The kept database carries the layout's names, and without a deployed commit an
            # unrecorded environment would read as never deployed and take the setting.
            record_layout(recorded, env, shared_layout(recorded, env), shared_base(recorded))
        facts.deployed_commit = None
        facts.mcp_ship_generation = None
        cleared = _clear_state_facts(recorded, env)
        save_config(project_root, recorded)
        # Both records name what the destroyed `state` database held: the session it issued
        # and the people still owed a password link.
        remove_record(project_root, login_record(env))
        remove_record(project_root, record_name(env))
        remove_record(project_root, ship_evidence_record(env))
        # A new deploy ships no host until the identity is confirmed again.
        remove_record(project_root, owed_ship_record(env))
    return {
        "env": env,
        "state_bucket": state_bucket,
        **done,
        **kept,
        "deployed_commit_cleared": recorded_here,
        "facts_cleared": cleared,
        "outputs_left": left,
    }


def _shared_leftovers(
    plane: ControlPlane, config: VectenConfig, env: str, values: dict, *, delete_data: bool
) -> dict:
    """What a shared-account environment leaves in Snowflake outside Terraform, read before
    any Terraform runs: data deletion refuses while any of it stays, printing the statements
    an administrator runs; a kept database lists it. Empty for the fixed layout, whose account
    holds this environment alone."""
    if not (has_snowflake_root(config) and config.has("mcp") and shared_layout(config, env)):
        return {}
    account = str(values["snowflake_account"])
    names = snowflake_names(config, env, account=account)
    try:
        found = read_leftovers(deploy_credentials(plane, env, account), names)
    except Failure as failure:
        if delete_data:
            raise
        return {"kept_in_snowflake": None, "kept_unread": failure.message}
    if delete_data and found.blocks_data_deletion:
        statements = found.statements()
        raise Failure(
            ExitCode.REFUSED,
            f"users or roles {names.provisioner_role} owns, its user or the integration "
            f"{names.integration} stay in Snowflake, and the users' sign-in policies live in "
            "the database --delete-data drops. The MCP sign-in policy references the integration "
            "and must be dropped before it. If an ACCOUNTADMIN has confirmed that the "
            f"database {names.database} was already dropped, skip only the DROP AUTHENTICATION "
            "POLICY statement. Nothing was destroyed. "
            "Have an ACCOUNTADMIN run, in order:\n" + "\n".join(statements),
            details={"statements": statements},
        )
    return {} if delete_data else {"kept_in_snowflake": found.kept()}


# Facts whose subject lives in the environment's `state` database, which destroy deletes:
# a new deploy starts with an empty one.
STATE_FACTS = (
    "first_user_added",
    "admin_link_issued",
    "connector_access_applied",
    "area_access_applied",
)
ACCESS_FACTS = ("connector_access_applied", "area_access_applied")


def _clear_state_facts(config: VectenConfig, env: str) -> list[str]:
    """Reset the facts a new deploy must walk again; the names of those that held a value.

    On a Snowflake root the MCP's identity needs the administrator's script again: the
    provisioner role it grants either went with `--delete-data` or still owns accounts the
    new `state` does not know.
    """
    facts = config.environments[env]
    names = list(STATE_FACTS)
    if has_snowflake_root(config) and config.has("mcp"):
        names.append("provisioner_script_run")
    cleared = [name for name in names if getattr(facts, name)]
    for name in cleared:
        setattr(facts, name, [] if name in ACCESS_FACTS else False)
    return cleared
