#!/usr/bin/env python3
"""Estimate a live run's cost against the ceiling, total what it spent, and sweep for leftovers."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

COMBOS = (
    "aws-postgres",
    "aws-snowflake",
    "scaleway-postgres",
    "scaleway-snowflake",
    "azure-postgres",
    "azure-snowflake",
    "gcp-postgres",
)
PROFILE = {"aws": "standard", "scaleway": "minimal", "azure": "minimal", "gcp": "minimal"}
CEILING_USD = 60
HOURS_PER_MONTH = 730
REFUSED = 2
OVER_CEILING = 3
OUTSIDE_WRAPPER = 3
LISTING_FAILED = 4
UNKNOWN = "unknown"
TAG = "vecten:project"
ENV_TAG = "vecten:env"
TIMEOUT_SECONDS = 120
# The vecten of this interpreter: the settings run this script unsandboxed, so it must not run
# the code of the directory it is run in, which the agent edits.
ESTIMATE = [sys.executable, "-I", "-m", "vecten.cli.app", "estimate"]

# The rendered Terraform root sets `vecten:project` and `vecten:env` as the AWS provider's
# default tags, so every AWS resource Terraform creates carries both. The tagging API answers
# for one region, so the listing runs once per enabled region.
AWS_REGIONS = ["aws", "ec2", "describe-regions", "--output", "json"]
AWS_TAGGED = [
    "aws",
    "resourcegroupstaggingapi",
    "get-resources",
    "--tag-filters",
    f"Key={TAG}",
    "--output",
    "json",
]
AWS_SECRETS = [
    "aws",
    "secretsmanager",
    "list-secrets",
    "--filters",
    "Key=name,Values=vecten/",
    "--output",
    "json",
]
AWS_ROLES = ["aws", "iam", "list-roles", "--output", "json"]
AWS_POLICIES = ["aws", "iam", "list-policies", "--scope", "Local", "--output", "json"]
AWS_BUCKETS = ["aws", "s3api", "list-buckets", "--output", "json"]
SCW_PROJECTS = ["scw", "account", "project", "list", "-o", "json"]
SCW_APPLICATIONS = ["scw", "iam", "application", "list", "-o", "json"]
SCW_KEYS = ["scw", "iam", "api-key", "list", "-o", "json"]
# `{project_id}` is filled per Scaleway project: a listing without it covers one project only.
SCW_INSTANCES = [
    "scw",
    "instance",
    "server",
    "list",
    "zone=all",
    "project-id={project_id}",
    "-o",
    "json",
]
SCW_DATABASES = [
    "scw",
    "rdb",
    "instance",
    "list",
    "region=all",
    "project-id={project_id}",
    "-o",
    "json",
]
# Azure names are partly hashes, so only the `vecten:project` and `vecten:env` tags, which a
# soft-deleted vault keeps, tell whose a resource is. Each listing spans every region.
AZ_GROUPS = ["az", "group", "list", "-o", "json"]
AZ_RESOURCES = ["az", "resource", "list", "-o", "json"]
AZ_DELETED_VAULTS = ["az", "keyvault", "list-deleted", "--resource-type", "vault", "-o", "json"]
AZURE_UNVERIFIED = "allow.toml has no [azure], so the wrapper verified no Azure identity"
# A purge takes minutes; the next sweep shows whether it finished.
AZ_PURGE = ["az", "keyvault", "purge", "--no-wait"]
# The guard has refused any project but the live-check ones, so every project listed is swept.
GCP_PROJECTS = ["gcloud", "projects", "list", "--format", "json"]
GCP_RESOURCES = [
    "gcloud", "asset", "search-all-resources", "--scope", "projects/{project_id}",
    "--query", "labels.vecten_project:*", "--format", "json",
]  # fmt: skip
GCP_ACCOUNTS = [
    "gcloud", "iam", "service-accounts", "list", "--project", "{project_id}", "--format", "json",
]  # fmt: skip
GCP_INSTANCES = [
    "gcloud",
    "sql",
    "instances",
    "list",
    "--project",
    "{project_id}",
    "--format",
    "json",
]
GCP_BACKUPS = ["gcloud", "sql", "backups", "list", "--project", "{project_id}", "--format", "json"]
GCP_BACKUP_DELETE = ["gcloud", "sql", "backups", "delete"]
GCP_LABELS = ("vecten_project", "vecten_env")
# The project shows among its own labelled resources; the project-label listing reports it.
GCP_PROJECT_ASSET = "cloudresourcemanager.googleapis.com/Project"
GCP_LIVECHECK = "vecten-livecheck@"
GCP_UNVERIFIED = "allow.toml has no [gcp], so the wrapper verified no Google Cloud identity"
# The marker the wrapper sets for each cloud whose identity it verified, and what a run without
# it is told.
UNVERIFIED = {
    "azure": ("VECTEN_LIVE_AZURE", AZURE_UNVERIFIED),
    "gcp": ("VECTEN_LIVE_GCP", GCP_UNVERIFIED),
}
# Bootstrap's own names: `-<suffix>` after a `vecten-<project>-<env>` prefix.
OWNED_SUFFIX = re.compile(r"-(deploy|plan|boundary|platform|mcp|main|state(-\d{12})?)")

# Mirrors names.name_prefix: `vecten-<project slug cut to 44 - len(env slug)>-<env slug>`.
PREFIX = "vecten-"
SLUG_BUDGET = 44


class Refused(Exception):
    pass


class ListingError(Exception):
    pass


class Found(NamedTuple):
    kind: str
    name: str
    project: str
    env: str | None = None


class Leftover(NamedTuple):
    cloud: str
    kind: str
    name: str
    project: str
    env: str | None = None


class PartialListing(Exception):
    """A listing that found `found` but failed for the parts named in `failures`."""

    def __init__(self, found: list[Found], failures: list[str]) -> None:
        super().__init__("; ".join(failures))
        self.found = found
        self.failures = failures


class Environment(NamedTuple):
    combination: str
    project: str
    env: str
    created_at: datetime
    destroyed_at: datetime | None

    @classmethod
    def parse(cls, raw: dict) -> Environment:
        try:
            combination = str(raw["combination"])
            if combination not in COMBOS:
                raise Refused(f"the created file names unknown combination {combination!r}")
            destroyed = raw.get("destroyed_at")
            return cls(
                combination,
                str(raw["project"]),
                str(raw["env"]),
                _moment(raw["created_at"]),
                _moment(destroyed) if destroyed else None,
            )
        except (KeyError, TypeError, ValueError) as error:
            raise Refused(f"an entry of the created file is malformed: {error!r}") from None


class SweepResult(NamedTuple):
    leftovers: list[Leftover]
    failed: list[str]


Lister = Callable[[], list[Found]]


def _moment(value: object) -> datetime:
    moment = datetime.fromisoformat(str(value))
    if moment.tzinfo is None:
        raise ValueError(f"{value!r} has no timezone")
    return moment


def _slug(value: str) -> str:
    out = "".join(c if c.isascii() and (c.islower() or c.isdigit()) else "-" for c in value.lower())
    return "-".join(part for part in out.split("-") if part)


def name_prefix(project: str, env: str) -> str:
    env_slug = _slug(env)
    part = _slug(project)[: SLUG_BUDGET - len(env_slug)].rstrip("-")
    return f"{PREFIX}{part}-{env_slug}"


def owner_of(environments: Sequence[Environment]) -> Callable[[str], tuple[str, str | None]]:
    """The (project, env) whose name prefix, then one of bootstrap's own suffixes, makes `name`.

    A name that is only a prefix match, such as `vecten-acme-prod-x-plan` for project `acme`
    and env `prod`, may belong to another environment, so it stays unclaimed.
    """
    prefixes = sorted(
        ((name_prefix(e.project, e.env), e.project, e.env) for e in environments),
        key=lambda item: len(item[0]),
        reverse=True,
    )

    def owner(name: str) -> tuple[str, str | None]:
        for prefix, project, env in prefixes:
            rest = name.removeprefix(prefix)
            if name.startswith(prefix) and (rest == "" or OWNED_SUFFIX.fullmatch(rest)):
                return project, env
        return UNKNOWN, None

    return owner


def estimate(
    combinations: Sequence[str], hours: float, monthly: Callable[[str, str, str], float]
) -> float:
    return sum(_cost(c, hours, monthly) for c in combinations)


def _cost(combination: str, hours: float, monthly: Callable[[str, str, str], float]) -> float:
    cloud, warehouse = combination.split("-")
    price = monthly(cloud, PROFILE[cloud], warehouse)
    if not math.isfinite(price) or price < 0:
        raise Refused(f"the monthly price of {combination} is {price}, not a usable number")
    return price / HOURS_PER_MONTH * hours


def vecten_monthly(cloud: str, profile: str, warehouse: str) -> float:
    cmd = [*ESTIMATE, "--cloud", cloud, "--profile", profile, "--warehouse", warehouse, "--json"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise Refused(f"vecten estimate did not finish in {TIMEOUT_SECONDS} seconds") from None
    except OSError as error:
        raise Refused(f"vecten estimate did not run: {error}") from None
    if result.returncode != 0:
        raise Refused(f"vecten estimate failed for {cloud}-{warehouse}: {_last(result.stderr)}")
    try:
        return float(json.loads(result.stdout)["clouds"][cloud]["monthly_usd"])
    except ValueError, KeyError, TypeError:
        raise Refused(f"vecten estimate printed no monthly price for {cloud}") from None


def _last(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else "no output"


def _first(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[0] if lines else "no message"


def run_cloud(cmd: Sequence[str]) -> str:
    """The standard output of a cloud command that succeeded."""
    try:
        result = subprocess.run(list(cmd), capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise ListingError(f"{cmd[0]} did not finish in {TIMEOUT_SECONDS} seconds") from None
    except OSError as error:
        raise ListingError(f"{cmd[0]} did not run: {error.strerror or error}") from None
    if result.returncode != 0:
        raise ListingError(f"{cmd[0]} exited {result.returncode}: {_last(result.stderr)}")
    return result.stdout


def run_json(cmd: Sequence[str]) -> object:
    stdout = run_cloud(cmd)
    try:
        return json.loads(stdout)
    except ValueError:
        raise ListingError(f"{cmd[0]} printed output that is not JSON") from None


# Every cloud CLI listing is read through these, so a listing in another shape is reported by
# what it lacks, where a bare KeyError would print only the key; the sweep names the listing.
Record = Mapping[str, object]


def _record(value: object, what: str) -> Record:
    if not isinstance(value, dict):
        raise ListingError(f"{what} is not a JSON object")
    return value


def _records(value: object, what: str) -> list[Record]:
    if not isinstance(value, list):
        raise ListingError(f"{what} is not a JSON list")
    return [_record(item, f"an item of {what}") for item in value]


def _text(record: Record, field: str) -> str:
    value = record.get(field)
    if not isinstance(value, str):
        raise ListingError(f"a listed item has no text {field}")
    return value


def _texts(value: object, what: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ListingError(f"{what} is not a list of text")
    return value


def run_records(cmd: Sequence[str], key: str | None = None) -> list[Record]:
    """The JSON list a command prints, or the list under `key` of the object it prints."""
    document = run_json(cmd)
    if key is None:
        return _records(document, f"the output of {cmd[0]}")
    return _records(_record(document, f"the output of {cmd[0]}").get(key), f"{cmd[0]} {key}")


def _tag_value(tags: Sequence[str], wanted: str) -> str | None:
    for tag in tags:
        key, _, value = tag.partition("=")
        if key == wanted and value:
            return value
    return None


def _azure_tags(item: Record) -> tuple[str | None, str | None]:
    # Azure matches tag names in any case and returns them in the case they were written with.
    listed = _record(item.get("tags") or {}, "azure tags")
    tags = {key.lower(): value for key, value in listed.items()}
    project, env = tags.get(TAG), tags.get(ENV_TAG)
    if not isinstance(project, str | None) or not isinstance(env, str | None):
        raise ListingError("an azure tag value is not text")
    return project, env


def _gcp_owner(
    environments: Sequence[Environment],
) -> Callable[[object], tuple[str, str | None]]:
    """The (project, env) a resource's Google Cloud labels name, as the created file spells
    them: label values are lowercase, so the labels hold the names' slugs."""
    spelled = {(_slug(e.project), _slug(e.env)): (e.project, e.env) for e in environments}

    def owner(labels: object) -> tuple[str, str | None]:
        listed = _record(labels or {}, "gcp labels")
        project, env = (listed.get(key) for key in GCP_LABELS)
        if not isinstance(project, str) or not project:
            return UNKNOWN, None
        if not isinstance(env, str | None):
            raise ListingError("a gcp label value is not text")
        return spelled.get((project, env or ""), (project, env))

    return owner


def real_listers(
    owner: Callable[[str], tuple[str, str | None]], environments: Sequence[Environment] = ()
) -> dict[tuple[str, str], Lister]:
    """Each listing keyed by (cloud, kind), in the order the sweep runs them.

    Resources the infrastructure code tags carry their project in the tag. What bootstrap
    makes outside Terraform is found by the names in deploy/names.py, deploy/aws/bootstrap.py
    and deploy/scaleway/bootstrap.py: the AWS state bucket, `vecten/<project>/<env>/` secrets,
    the deploy and plan roles and the boundary policy; the Scaleway projects (their description
    marker names the project), the IAM applications and their keys.
    """

    def aws_tagged() -> list[Found]:
        regions = [_text(r, "RegionName") for r in run_records(AWS_REGIONS, "Regions")]
        out: list[Found] = []
        failures = []
        for region in regions:
            try:
                cmd = [*AWS_TAGGED, "--region", region]
                for item in run_records(cmd, "ResourceTagMappingList"):
                    pairs = _records(item.get("Tags"), "ResourceTagMappingList Tags")
                    tags = {_text(t, "Key"): _text(t, "Value") for t in pairs}
                    if TAG in tags:
                        arn = _text(item, "ResourceARN")
                        out.append(Found("tagged", arn, tags[TAG], tags.get(ENV_TAG)))
            except Exception as error:
                failures.append(f"region {region}: {_first(str(error))}")
        if failures:
            raise PartialListing(out, failures)
        return out

    def aws_secrets() -> list[Found]:
        names = [_text(s, "Name") for s in run_records(AWS_SECRETS, "SecretList")]
        return [Found("secret", n, *n.split("/")[1:3]) for n in names if n.count("/") >= 3]

    def aws_roles() -> list[Found]:
        names = [_text(r, "RoleName") for r in run_records(AWS_ROLES, "Roles")]
        wanted = [n for n in names if n.startswith(PREFIX) and n.endswith(("-deploy", "-plan"))]
        return [Found("role", n, *owner(n)) for n in wanted]

    def aws_policies() -> list[Found]:
        names = [_text(p, "PolicyName") for p in run_records(AWS_POLICIES, "Policies")]
        wanted = [n for n in names if n.startswith(PREFIX) and n.endswith("-boundary")]
        return [Found("boundary-policy", n, *owner(n)) for n in wanted]

    def aws_buckets() -> list[Found]:
        names = [_text(b, "Name") for b in run_records(AWS_BUCKETS, "Buckets")]
        wanted = [n for n in names if n.startswith(PREFIX) and "-state-" in n]
        return [Found("state-bucket", n, *owner(n)) for n in wanted]

    def marker_projects() -> list[dict[str, str]]:
        out = []
        for item in run_records(SCW_PROJECTS):
            parts = str(item.get("description") or "").split(":", 2)
            if len(parts) == 3 and parts[0] == "vecten" and parts[1] in ("resources", "state"):
                project, _, env = parts[2].rpartition(":")
                project_id = _text(item, "id")
                label = f"{_text(item, 'name')} ({project_id})"
                out.append({"id": project_id, "label": label, "project": project, "env": env})
        return out

    projects_once: list = []

    def scw_marker_projects() -> list[dict[str, str]]:
        if not projects_once:
            try:
                projects_once.append(marker_projects())
            except Exception as error:
                projects_once.append(error)
        if isinstance(projects_once[0], Exception):
            raise projects_once[0]
        return projects_once[0]

    def scw_projects() -> list[Found]:
        return [Found("project", p["label"], p["project"], p["env"]) for p in scw_marker_projects()]

    def scw_applications() -> list[Found]:
        named = [(_text(a, "name"), _text(a, "id")) for a in run_records(SCW_APPLICATIONS)]
        return [
            Found("application", f"{name} ({app_id})", *owner(name))
            for name, app_id in named
            if name.startswith(PREFIX)
        ]

    def scw_keys() -> list[Found]:
        names = {_text(a, "id"): _text(a, "name") for a in run_records(SCW_APPLICATIONS)}
        out = []
        for key in run_records(SCW_KEYS):
            name = names.get(str(key.get("application_id")), "")
            if name.startswith(PREFIX):
                out.append(Found("api-key", _text(key, "access_key"), *owner(name)))
        return out

    def scw_tagged(template: list[str], kind: str) -> list[Found]:
        try:
            projects = scw_marker_projects()
        except Exception as error:
            raise ListingError(
                f"cannot scope to the vecten projects: {_first(str(error))}"
            ) from None
        out: list[Found] = []
        failures = []
        for project in projects:
            cmd = [part.format(project_id=project["id"]) for part in template]
            try:
                for item in run_records(cmd):
                    tags = _texts(item.get("tags") or [], "scaleway tags")
                    tagged = _tag_value(tags, TAG)
                    if tagged:
                        name = f"{_text(item, 'name')} ({_text(item, 'id')})"
                        out.append(Found(kind, name, tagged, _tag_value(tags, ENV_TAG)))
            except Exception as error:
                failures.append(f"project {project['label']}: {_first(str(error))}")
        if failures:
            raise PartialListing(out, failures)
        return out

    def azure_groups() -> list[Found]:
        found = []
        for group in run_records(AZ_GROUPS):
            project, env = _azure_tags(group)
            if project:
                found.append(Found("resource-group", _text(group, "name"), project, env))
        return found

    def azure_resources() -> list[Found]:
        # A resource is reported with its group, not on its own, only when it carries the
        # group's own tags; group names are case-insensitive and Azure reports them in either
        # case.
        groups = {_text(g, "name").lower(): _azure_tags(g) for g in run_records(AZ_GROUPS)}
        found = []
        for resource in run_records(AZ_RESOURCES):
            project, env = _azure_tags(resource)
            group = groups.get(str(resource.get("resourceGroup", "")).lower())
            if project and group != (project, env):
                found.append(Found("resource", _text(resource, "id"), project, env))
        return found

    def azure_deleted_vaults() -> list[Found]:
        found = []
        for vault in run_records(AZ_DELETED_VAULTS):
            project, env = _azure_tags(_record(vault.get("properties") or {}, "vault properties"))
            if project:
                found.append(Found("deleted-vault", _text(vault, "name"), project, env))
        return found

    gcp_owner = _gcp_owner(environments)
    gcp_projects_once: list = []

    def gcp_projects() -> list[tuple[str, tuple[str, str | None]]]:
        if not gcp_projects_once:
            try:
                listed = run_records(GCP_PROJECTS)
                gcp_projects_once.append(
                    [(_text(p, "projectId"), gcp_owner(p.get("labels"))) for p in listed]
                )
            except Exception as error:
                gcp_projects_once.append(error)
        if isinstance(gcp_projects_once[0], Exception):
            raise gcp_projects_once[0]
        return gcp_projects_once[0]

    def per_gcp_project(
        list_one: Callable[[str, tuple[str, str | None]], list[Found]],
    ) -> list[Found]:
        out: list[Found] = []
        failures = []
        for project_id, labelled in gcp_projects():
            try:
                out += list_one(project_id, labelled)
            except Exception as error:
                failures.append(f"project {project_id}: {_first(str(error))}")
        if failures:
            raise PartialListing(out, failures)
        return out

    def gcp_command(template: list[str], project_id: str) -> list[str]:
        return [part.format(project_id=project_id) for part in template]

    def gcp_resources(project_id: str, _: tuple[str, str | None]) -> list[Found]:
        return [
            Found("resource", _text(item, "name"), *gcp_owner(item.get("labels")))
            for item in run_records(gcp_command(GCP_RESOURCES, project_id))
            if item.get("assetType") != GCP_PROJECT_ASSET
        ]

    # Service accounts and backups take no labels; a project holds one environment, the one its
    # own labels name, so they are that environment's.
    def gcp_accounts(project_id: str, labelled: tuple[str, str | None]) -> list[Found]:
        emails = [_text(a, "email") for a in run_records(gcp_command(GCP_ACCOUNTS, project_id))]
        return [
            Found("service-account", email, *labelled)
            for email in emails
            if email.startswith(PREFIX) and not email.startswith(GCP_LIVECHECK)
        ]

    def gcp_backups(project_id: str, labelled: tuple[str, str | None]) -> list[Found]:
        # A live instance's backups go with it; one that outlived its instance is left over.
        instances = run_records(gcp_command(GCP_INSTANCES, project_id))
        live = {_text(i, "name") for i in instances}
        return [
            Found("backup", f"projects/{project_id}/backups/{_text(b, 'name')}", *labelled)
            for b in run_records(gcp_command(GCP_BACKUPS, project_id))
            if _text(b, "instance") not in live
        ]

    def gcp_labelled_projects() -> list[Found]:
        return [
            Found("project-label", project_id, *labelled)
            for project_id, labelled in gcp_projects()
            if labelled[0] != UNKNOWN
        ]

    return {
        ("aws", "tagged"): aws_tagged,
        ("aws", "secret"): aws_secrets,
        ("aws", "role"): aws_roles,
        ("aws", "boundary-policy"): aws_policies,
        ("aws", "state-bucket"): aws_buckets,
        ("scaleway", "instance"): lambda: scw_tagged(SCW_INSTANCES, "instance"),
        ("scaleway", "database"): lambda: scw_tagged(SCW_DATABASES, "database"),
        ("scaleway", "project"): scw_projects,
        ("scaleway", "application"): scw_applications,
        ("scaleway", "api-key"): scw_keys,
        ("azure", "resource-group"): azure_groups,
        ("azure", "resource"): azure_resources,
        ("azure", "deleted-vault"): azure_deleted_vaults,
        ("gcp", "resource"): lambda: per_gcp_project(gcp_resources),
        ("gcp", "service-account"): lambda: per_gcp_project(gcp_accounts),
        ("gcp", "backup"): lambda: per_gcp_project(gcp_backups),
        ("gcp", "project-label"): gcp_labelled_projects,
    }


def _cloud(environment: Environment) -> str:
    return environment.combination.split("-")[0]


def sweep(
    environments: Sequence[Environment], listers: dict[tuple[str, str], Lister]
) -> SweepResult:
    live = [e for e in environments if e.destroyed_at is None]
    live_envs = {(_cloud(e), e.project, e.env) for e in live}
    live_projects = {(_cloud(e), e.project) for e in live}

    def accounted(cloud: str, found: Found) -> bool:
        if found.env is None:
            return (cloud, found.project) in live_projects
        return (cloud, found.project, found.env) in live_envs

    leftovers: list[Leftover] = []
    failed: list[str] = []
    for (cloud, kind), lister in listers.items():
        try:
            found = lister()
        except PartialListing as partial:
            found = partial.found
            failed += [f"could not list {cloud} {kind}: {detail}" for detail in partial.failures]
        except Exception as error:  # a listing that fails for any reason must not read as clean
            failed.append(f"could not list {cloud} {kind}: {_first(str(error))}")
            continue
        leftovers += [
            Leftover(cloud, kind, f.name, f.project, f.env)
            for f in found
            if not accounted(cloud, f)
        ]
    return SweepResult(leftovers, failed)


def purge_deleted_vaults(
    leftovers: Sequence[Leftover], environments: Sequence[Environment]
) -> tuple[list[str], list[str]]:
    """Ask Azure to purge each soft-deleted vault among `leftovers` that a destroyed Azure
    environment of the run left, so a recycled sandbox can reuse its name; another project's
    vault is never the run's to remove, nor one whose tags only an AWS or Scaleway environment
    matches. Return the vaults asked for and a line for each that failed."""
    destroyed = {
        (e.project, e.env)
        for e in environments
        if e.destroyed_at is not None and _cloud(e) == "azure"
    }
    names = {
        item.name
        for item in leftovers
        if (item.cloud, item.kind) == ("azure", "deleted-vault")
        and (item.project, item.env) in destroyed
    }
    if not names:
        return [], []
    try:
        listed = run_records(AZ_DELETED_VAULTS)
    except ListingError as error:
        return [], [f"could not purge azure deleted vaults: {_first(str(error))}"]
    requested, failed = [], []
    for vault in listed:
        name = vault.get("name")
        if not isinstance(name, str) or name not in names:
            continue
        properties = vault.get("properties") or {}
        location = str(properties.get("location") if isinstance(properties, dict) else None)
        try:
            run_cloud([*AZ_PURGE, "--name", name, "--location", location])
        except ListingError as error:
            failed.append(f"could not purge azure deleted-vault {name}: {_first(str(error))}")
        else:
            requested.append(name)
    return requested, failed


def delete_retained_backups(
    leftovers: Sequence[Leftover], environments: Sequence[Environment]
) -> tuple[list[str], list[str]]:
    """Delete each backup among `leftovers` that outlived an instance of a destroyed Google
    Cloud environment of the run; a final snapshot bills until it is deleted, and another
    project's is never the run's to remove. Return the backups asked for and a line for each
    that failed."""
    destroyed = {
        (e.project, e.env)
        for e in environments
        if e.destroyed_at is not None and _cloud(e) == "gcp"
    }
    requested, failed = [], []
    for item in leftovers:
        if (item.cloud, item.kind) != ("gcp", "backup") or (
            item.project,
            item.env,
        ) not in destroyed:
            continue
        _, project_id, _, backup = item.name.split("/", 3)
        try:
            run_cloud([*GCP_BACKUP_DELETE, backup, "--project", project_id, "--quiet"])
        except ListingError as error:
            failed.append(f"could not delete gcp backup {item.name}: {_first(str(error))}")
        else:
            requested.append(item.name)
    return requested, failed


def load_created(path: Path) -> list[Environment]:
    try:
        document = json.loads(path.read_text())
        raw = document["environments"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise Refused(f"cannot read the created file {path}: {error}") from None
    if not isinstance(raw, list) or not all(isinstance(item, dict) for item in raw):
        raise Refused(f"the created file {path} has no list of environments")
    return [Environment.parse(item) for item in raw]


def _dollars(value: float) -> str:
    return f"${value:,.2f}"


def _report(per_combination: dict[str, float], as_json: bool, over: bool | None = None) -> None:
    total = sum(per_combination.values())
    if as_json:
        document = {
            "combinations": {c: round(v, 2) for c, v in per_combination.items()},
            "total_usd": round(total, 2),
        }
        if over is not None:
            document |= {"ceiling_usd": CEILING_USD, "over_ceiling": over}
        print(json.dumps(document))
        return
    for combination, value in per_combination.items():
        print(f"{combination:<20} {_dollars(value)}")
    print(f"{'total':<20} {_dollars(total)}")


def run_estimate(
    combinations: str, hours: float, as_json: bool, monthly: Callable[[str, str, str], float]
) -> int:
    names = [c for c in combinations.split(",") if c]
    unknown = [c for c in names if c not in COMBOS]
    if not names or unknown:
        raise Refused(
            f"unknown combinations {unknown or combinations!r}; known: {', '.join(COMBOS)}"
        )
    if not math.isfinite(hours) or hours <= 0:
        raise Refused("--hours must be a number above zero")
    return _over_ceiling({c: _cost(c, hours, monthly) for c in names}, as_json)


def _over_ceiling(per: dict[str, float], as_json: bool) -> int:
    over = round(sum(per.values()), 2) > CEILING_USD
    _report(per, as_json, over)
    if over:
        print(f"cost: over the ${CEILING_USD} ceiling: ask the maintainer", file=sys.stderr)
        return OVER_CEILING
    return 0


def run_spent(
    path: Path, as_json: bool, monthly: Callable[[str, str, str], float], now: datetime
) -> int:
    per: dict[str, float] = {}
    for env in load_created(path):
        hours = ((env.destroyed_at or now) - env.created_at).total_seconds() / 3600
        per[env.combination] = per.get(env.combination, 0.0) + _cost(
            env.combination, max(hours, 0.0), monthly
        )
    return _over_ceiling({c: per[c] for c in COMBOS if c in per}, as_json)


def run_sweep(
    path: Path,
    as_json: bool,
    listers: dict[tuple[str, str], Lister] | None,
    purge: bool = False,
    delete_backups: bool = False,
) -> int:
    environments = load_created(path)
    table = listers or real_listers(owner_of(environments), environments)
    # The wrapper sets a cloud's marker only when it has verified that cloud's identity; without
    # it the CLI would answer for whatever sign-in it finds.
    skipped = [cloud for cloud, (marker, _) in UNVERIFIED.items() if os.environ.get(marker) != "1"]
    if "azure" in skipped and purge:
        raise Refused(f"cannot purge deleted vaults: {AZURE_UNVERIFIED}")
    if "gcp" in skipped and delete_backups:
        raise Refused(f"cannot delete retained backups: {GCP_UNVERIFIED}")
    table = {key: lister for key, lister in table.items() if key[0] not in skipped}
    result = sweep(environments, table)
    requested, purge_failed = (
        purge_deleted_vaults(result.leftovers, environments) if purge else ([], [])
    )
    deleted, delete_failed = (
        delete_retained_backups(result.leftovers, environments) if delete_backups else ([], [])
    )
    failed = [*result.failed, *purge_failed, *delete_failed]
    # A skipped cloud that the created file deployed to cannot have been proven clean.
    failed += [
        f"could not list {cloud}: the created file has {cloud} environments"
        f" and {UNVERIFIED[cloud][1]}"
        for cloud in skipped
        if any(_cloud(e) == cloud for e in environments)
    ]
    if as_json:
        document = {
            "leftovers": [leftover._asdict() for leftover in result.leftovers],
            "failed": failed,
            "skipped": skipped,
        }
        if purge:
            document["purge_requested"] = requested
        if delete_backups:
            document["delete_requested"] = deleted
        print(json.dumps(document))
    else:
        for cloud in skipped:
            print(f"{cloud} not swept: {UNVERIFIED[cloud][1]}")
        for line in failed:
            print(line)
        for item in result.leftovers:
            where = f"project {item.project}" + (f", env {item.env}" if item.env else "")
            print(f"leftover: {item.cloud} {item.kind} {item.name} ({where})")
        for name in requested:
            print(f"purge requested: {name}")
        for name in deleted:
            print(f"delete requested: {name}")
        if not failed and not result.leftovers:
            print("nothing left on the clouds swept" if skipped else "nothing left")
    if failed:
        return LISTING_FAILED
    return 1 if result.leftovers else 0


def main(
    argv: Sequence[str] | None = None,
    *,
    monthly: Callable[[str, str, str], float] | None = None,
    listers: dict[tuple[str, str], Lister] | None = None,
    now: datetime | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    est = commands.add_parser("estimate", help="price a run against the ceiling")
    est.add_argument("--combinations", required=True, help="comma-separated combinations")
    est.add_argument("--hours", type=float, required=True)
    spent = commands.add_parser("spent", help="price the environments of the created file")
    sweeper = commands.add_parser("sweep", help="list what no live environment accounts for")
    for sub in (spent, sweeper):
        sub.add_argument("--created", type=Path, required=True)
    sweeper.add_argument(
        "--purge-deleted-vaults",
        action="store_true",
        help="purge the soft-deleted Azure vaults of the created file's destroyed environments;"
        " this cannot be undone",
    )
    sweeper.add_argument(
        "--delete-retained-backups",
        action="store_true",
        help="delete the Cloud SQL backups that outlived the instances of the created file's"
        " destroyed Google Cloud environments; this cannot be undone",
    )
    for sub in (est, spent, sweeper):
        sub.add_argument("--json", action="store_true", help="print one JSON document only")
    args = parser.parse_args(argv)
    price = monthly or vecten_monthly
    # Outside the wrapper the cloud CLIs would list the maintainer's own accounts.
    if args.command == "sweep" and os.environ.get("VECTEN_LIVE") != "1":
        print(
            "cost: sweep lists the test accounts only; run it as"
            " `<tools copy>/scripts/live/live cost sweep …`",
            file=sys.stderr,
        )
        return OUTSIDE_WRAPPER
    try:
        if args.command == "estimate":
            return run_estimate(args.combinations, args.hours, args.json, price)
        if args.command == "spent":
            return run_spent(args.created, args.json, price, now or datetime.now(UTC))
        return run_sweep(
            args.created,
            args.json,
            listers,
            args.purge_deleted_vaults,
            args.delete_retained_backups,
        )
    except Refused as error:
        print(f"cost: {error}", file=sys.stderr)
        return REFUSED


if __name__ == "__main__":
    sys.exit(main())
