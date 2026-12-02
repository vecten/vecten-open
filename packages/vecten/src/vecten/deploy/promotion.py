"""The promotion order as deploy commands read it, what each environment shipped last, and
the checkout a promoted commit ships from.

`vecten_shared.config` checks the order's shape for every reader of `vecten.toml`; the tfvars
of each environment and the release that rendered the workflows exist only in a project
checkout, so the commands that act on the order check them here.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import tomllib
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from vecten.deploy.github_env import (
    SHIPPED_SEARCH_LIMIT,
    last_shipped,
    ship_context,
    ship_status,
)
from vecten.deploy.guards import _git, branch_ref
from vecten.deploy.snowflake import has_snowflake_root, owed_ship_record
from vecten.deploy.tfvars import env_tfvars_path
from vecten.github.gh import ToolRunner
from vecten_shared.config import (
    CONFIG_FILE,
    DEFAULT_PROMOTION,
    EnvironmentFacts,
    McpSection,
    ProjectSection,
    VectenConfig,
    WarehouseKind,
    WarehouseSection,
    load_config,
    promotion_problem,
    promotion_scaffold_problem,
    save_config,
)
from vecten_shared.extension_record import RECORD_FILE, Extension, parse_record
from vecten_shared.names import env_name_problem
from vecten_shared.output import ExitCode, Failure
from vecten_shared.records import read_record, write_record

__all__ = [
    "FETCHED",
    "SHIPPED_SEARCH_LIMIT",
    "COMMIT_KEYS",
    "CommitFiles",
    "HeadFacts",
    "fetched_commit",
    "previous_in",
    "fetch_default_branch",
    "given_commit",
    "newest_shipped",
    "promoted_tree",
    "promotion_order",
    "read_commit_files",
    "read_fetched_facts",
    "show_commit_file",
    "require_shipped_by",
    "ship_context",
]

# The default branch's head as `fetch_default_branch` left it.
FETCHED = "FETCH_HEAD"
# A commit id a person types, abbreviated or full; nothing git would read as an option.
_COMMIT_REF = re.compile(r"[0-9a-f]{7,40}")
_FULL_COMMIT = re.compile(r"[0-9a-f]{40}")


def promotion_order(project_root: Path, config: VectenConfig) -> tuple[str, ...]:
    """The order, refusing one an older workflow would ignore or that names an environment
    without `deploy/envs/<env>.tfvars`."""
    order = config.promotion_order()
    if config.deploy is None or config.deploy.promotion is None:
        return order
    problem = promotion_scaffold_problem(config)
    if problem:
        raise Failure(ExitCode.REFUSED, problem)
    for env in order:
        if not env_tfvars_path(project_root, env).is_file():
            raise Failure(
                ExitCode.CONFIG,
                f"{project_root / CONFIG_FILE}: deploy.promotion: {env} has no "
                f"deploy/envs/{env}.tfvars",
            )
    return order


def newest_shipped(
    gh: ToolRunner, project_root: Path, repository: str, branch: str, env: str
) -> str:
    """The commit `env` shipped last, refusing when none of the searched commits carries it."""
    found = last_shipped(gh, project_root, repository, branch, env)
    if found is None:
        raise Failure(
            ExitCode.PREREQUISITE,
            f"{env} shipped none of the last {SHIPPED_SEARCH_LIMIT} commits on {branch} (no "
            f"{ship_context(env)} success status); ship {env} first, or name a commit {env} "
            "shipped with --commit",
        )
    return found


def fetch_default_branch(git: ToolRunner, project_root: Path, branch: str) -> None:
    """Fetch the remote default branch, so a commit named on it is in this checkout."""
    _git(git, project_root, "fetch", "origin", branch_ref(branch))


def given_commit(git: ToolRunner, project_root: Path, ref: str) -> str:
    """The full id of the commit `ref`, an abbreviated or full commit id, names here."""
    if not _COMMIT_REF.fullmatch(ref):
        raise Failure(
            ExitCode.USAGE, f"--commit takes a commit id of 7 to 40 hex digits; got {ref!r}"
        )
    result = git.run(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], project_root)
    commit = result.stdout.strip()
    if result.returncode != 0 or not _FULL_COMMIT.fullmatch(commit):
        raise Failure(
            ExitCode.REFUSED,
            f"commit {ref} is not in this checkout; fetch the default branch or name a commit "
            "it holds",
        )
    return commit


def require_shipped_by(
    gh: ToolRunner,
    project_root: Path,
    repository: str,
    commit: str,
    env: str,
    previous: str,
) -> None:
    """Refuse `commit` for `env` unless `previous`, the environment before it, shipped it."""
    state = ship_status(gh, project_root, repository, commit, previous)
    if state != "success":
        found = f"is {state}" if state else "is missing"
        raise Failure(
            ExitCode.REFUSED,
            f"{previous} has not shipped commit {commit[:8]} (its {ship_context(previous)} "
            f"status {found}); {env} ships only a commit {previous} shipped",
        )


def previous_in(order: tuple[str, ...], env: str) -> str | None:
    """The environment `env` promotes from in `order`; None for the first or one outside it."""
    if env not in order:
        return None
    index = order.index(env)
    return order[index - 1] if index else None


@dataclass
class HeadFacts:
    """What a promoted run takes from the default branch's head: the order and the facts."""

    order: tuple[str, ...]
    environments: dict[str, EnvironmentFacts]
    warnings: list[str] = field(default_factory=list)


def fetched_commit(git: ToolRunner, project_root: Path) -> str:
    """The full id of the commit the last fetch of the default branch left in FETCH_HEAD."""
    commit = _git(git, project_root, "rev-parse", FETCHED).strip()
    if not _FULL_COMMIT.fullmatch(commit):
        raise Failure(ExitCode.TOOL_FAILED, f"git rev-parse {FETCHED} named no commit: {commit!r}")
    return commit


def read_fetched_facts(git: ToolRunner, project_root: Path) -> HeadFacts:
    """The promotion order and `[environments.*]` facts of the default branch's head as the
    last fetch of it left FETCH_HEAD, read leniently: what a run reads from that head, which
    this checkout may trail.

    The CLI that runs is the release the shipped commit pins, which may be older than the one
    that wrote the head's `vecten.toml`. It takes only what it knows from the head, names every
    fact it does not, and never parses the rest of that file.
    """
    return _head_facts(show_commit_file(git, project_root, FETCHED, CONFIG_FILE), _where(FETCHED))


def _head_facts(text: str, path: str) -> HeadFacts:
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise Failure(ExitCode.CONFIG, f"{path}: {exc}") from None
    deploy = raw.get("deploy")
    if not isinstance(deploy, dict):
        deploy = {}
    declared = deploy.get("promotion")
    order = DEFAULT_PROMOTION
    if declared is not None:
        if not isinstance(declared, list) or not all(isinstance(e, str) for e in declared):
            raise Failure(ExitCode.CONFIG, f"{path}: deploy.promotion: a list of environments")
        problem = promotion_problem(declared)
        if problem:
            raise Failure(ExitCode.CONFIG, f"{path}: deploy.promotion: {problem}")
        order = tuple(declared)
    known = set(EnvironmentFacts.model_fields)
    tables = raw.get("environments")
    if not isinstance(tables, dict):
        tables = {}
    environments: dict[str, EnvironmentFacts] = {}
    warnings: list[str] = []
    for env, table in tables.items():
        if env_name_problem(env) or not isinstance(table, dict):
            raise Failure(ExitCode.CONFIG, f"{path}: environments.{env} is no environment's facts")
        unknown = sorted(set(table) - known)
        if unknown:
            warnings.append(
                f"{CONFIG_FILE} [environments.{env}] sets {', '.join(unknown)}, which this "
                "vecten does not know; the promoted run went on without them"
            )
        try:
            environments[env] = EnvironmentFacts.model_validate(
                {key: value for key, value in table.items() if key in known}
            )
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(p) for p in first["loc"])
            raise Failure(
                ExitCode.CONFIG, f"{path}: environments.{env}.{where}: {first['msg']}"
            ) from None
    return HeadFacts(order, environments, warnings)


@contextmanager
def promoted_tree(
    git: ToolRunner, project_root: Path, commit: str, facts: dict[str, EnvironmentFacts]
) -> Generator[Path]:
    """A checkout of `commit` whose `vecten.toml` holds `facts`, the head's environment facts.

    The content, tfvars and Terraform roots come from the promoted commit, but the facts the
    CLI records describe the environments as they are now, which only the default branch's
    head knows.
    """
    with tempfile.TemporaryDirectory(prefix="vecten-promoted-") as tmp:
        tree = Path(tmp) / "tree"
        _git(git, project_root, "worktree", "add", "--detach", str(tree), commit)
        try:
            config = load_config(tree)
            config.environments.clear()
            config.environments.update(
                {env: found.model_copy(deep=True) for env, found in facts.items()}
            )
            save_config(tree, config)
            yield tree
        finally:
            git.run(["worktree", "remove", "--force", str(tree)], project_root)
            git.run(["worktree", "prune"], project_root)


def mcp_ship_receipt(config: VectenConfig, env: str) -> str | None:
    facts = config.environments.get(env)
    if not facts or not config.has("mcp"):
        return None
    # Promotion takes MCP settings from the selected commit and identity facts from the
    # default branch. A rollback or a ship of an older commit must describe those inputs.
    payload = [
        facts.mcp_ship_generation,
        facts.provisioner_script_run,
        config.mcp.model_dump(mode="json"),
    ]
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return f"Shipped MCP settings {digest}"


def ship_evidence_record(env: str) -> str:
    return f"mcp-ship-{env}"


def remember_mcp_ship(
    root: Path,
    config: VectenConfig,
    env: str,
    shipped: tuple[str, str, str] | None,
    git: ToolRunner,
) -> None:
    facts = config.environments.get(env)
    if not (config.promoted_from(env) and facts and config.has("mcp")):
        return
    if not (
        facts.mcp_ship_generation
        or (facts.provisioner_script_run and has_snowflake_root(config))
        or read_record(root, owed_ship_record(env)) is not None
    ):
        return
    if config.deploy is None:
        raise Failure(ExitCode.REFUSED, "this project has no deploy layer to record a ship of")
    name = ship_evidence_record(env)
    repository = config.deploy.github_repository
    prior = read_record(root, name) or {}
    if not shipped:
        # Absence from bounded history cannot invalidate a verified ship, or imply
        # that an established pre-generation environment has a promotion pending.
        if prior.get("repository") == repository or (
            facts.first_user_added and not facts.mcp_ship_generation
        ):
            return
        receipt, timestamp = None, ""
    else:
        commit, timestamp, receipt = shipped
        if prior.get("repository") == repository and timestamp < prior.get("timestamp", ""):
            return
        if not facts.mcp_ship_generation and not receipt.startswith("Shipped MCP settings "):
            try:
                content = show_commit_file(git, root, commit, CONFIG_FILE)
                deployed = McpSection.model_validate(tomllib.loads(content).get("mcp", {}))
            except Failure, OSError, tomllib.TOMLDecodeError, ValidationError:
                # A newly observed successful ship supersedes the old settings, even if
                # this checkout lacks its objects. A fetch and status can verify it later.
                receipt = None
            else:
                receipt = mcp_ship_receipt(config.model_copy(update={"mcp": deployed}), env)
    write_record(root, name, {"repository": repository, "shipped": receipt, "timestamp": timestamp})


@dataclass
class CommitFiles:
    """What a dispatched run reads from the commit it ships: of its `vecten.toml` only the
    keys `COMMIT_KEYS` names, the rest left at their defaults, with the head's environment
    facts as `promoted_tree` gives them; and its extension record."""

    config: VectenConfig
    record: dict[str, Extension]


# The keys the CI credential check and the Snowflake layout and base read, with their types;
# every one but `project.name` has a default. A shipped commit pins its own CLI, which may
# know keys this one does not, so nothing else of its `vecten.toml` is parsed.
COMMIT_KEYS: dict[str, Any] = {
    "extensions": list[str],
    "components": list[str],
    "project.name": str,
    "warehouse.kind": WarehouseKind,
    "warehouse.database": str,
    "warehouse.shared_account": bool,
}


def _commit_config(text: str, where: str, facts: dict[str, EnvironmentFacts]) -> VectenConfig:
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise Failure(ExitCode.CONFIG, f"{where}: {exc}") from None
    found: dict[str, dict[str, Any]] = {"": {}, "project": {}, "warehouse": {}}
    for name, kind in COMMIT_KEYS.items():
        table, _, key = name.rpartition(".")
        values = raw.get(table, {}) if table else raw
        if not isinstance(values, dict):
            raise Failure(ExitCode.CONFIG, f"{where}: {table}: not a table")
        if key not in values:
            if name == "project.name":
                raise Failure(ExitCode.CONFIG, f"{where}: {name}: missing")
            continue
        try:
            found[table][key] = TypeAdapter(kind).validate_python(values[key], strict=True)
        except ValidationError as exc:
            raise Failure(ExitCode.CONFIG, f"{where}: {name}: {exc.errors()[0]['msg']}") from None
    return VectenConfig.model_construct(
        **found[""],
        project=ProjectSection.model_construct(**found["project"]),
        warehouse=WarehouseSection.model_construct(**found["warehouse"]),
        environments={env: held.model_copy(deep=True) for env, held in facts.items()},
    )


def _where(commit: str) -> str:
    return f"{CONFIG_FILE} at {commit[:8] if _FULL_COMMIT.fullmatch(commit) else commit}"


def show_commit_file(git: ToolRunner, project_root: Path, commit: str, path: str) -> str:
    """The text of `path` at `commit`, `FETCHED` or a full commit id, refusing a commit this
    checkout does not hold, as a shallow clone or a failed fetch leaves it."""
    if git.run(["cat-file", "-e", f"{commit}^{{commit}}"], project_root).returncode != 0:
        raise Failure(
            ExitCode.REFUSED,
            f"commit {commit} is not in this checkout; fetch it with `git fetch origin "
            f"{commit}` (or `git fetch --unshallow` in a shallow clone) and run again",
        )
    return _git(git, project_root, "show", f"{commit}:{path}")


def read_commit_files(
    git: ToolRunner, project_root: Path, commit: str, facts: dict[str, EnvironmentFacts]
) -> CommitFiles:
    """`vecten.toml` and the extension record of `commit`, `FETCHED` or a full commit id this
    checkout holds, with `facts` as the environment facts; an unreadable record reads as none,
    as a checkout's."""
    text = show_commit_file(git, project_root, commit, CONFIG_FILE)
    config = _commit_config(text, _where(commit), facts)
    # git read the commit's vecten.toml, so a failed read of the record means the commit holds
    # none.
    shown = git.run(["show", f"{commit}:{RECORD_FILE}"], project_root)
    record = parse_record(shown.stdout) if shown.returncode == 0 else None
    return CommitFiles(config, record or {})
