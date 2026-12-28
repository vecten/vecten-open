"""What `bootstrap` creates in an environment's Google Cloud project with the human's login, who
needs Owner on it: the project's labels, its APIs, the state bucket, the identity pool GitHub
signs in through, the `vecten-deploy` and `vecten-plan` accounts, two accounts per host, and every
binding on the project, those accounts and the DNS zone. Every step reads before it writes, so a
rerun changes nothing that is already right.

The deploy account may change no policy of the project or of an account, since either right would
let it take any other. So a new host, or a host with other rights, needs bootstrap again.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple
from urllib.parse import quote

from vecten.deploy.gcp.api import (
    DNS,
    IAM,
    IAM_CREDENTIALS,
    RESOURCES,
    STORAGE,
    Api,
    GoogleError,
)
from vecten.deploy.gcp.policies import (
    Grant,
    reconciled,
    service_account,
    update,
)
from vecten.deploy.names import gcp_bucket_name, gcp_host_accounts
from vecten_shared import google_clients
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import scope_for
from vecten_shared.provider.gcp import gcp_secret_prefix

PROJECT_API = "cloudresourcemanager"
APIS = (
    PROJECT_API,
    "dns",
    "serviceusage",
    "iam",
    "iamcredentials",
    "sts",
    "storage",
    "compute",
    "sqladmin",
    "secretmanager",
    "servicenetworking",
)
HOST_KEYS = ("main", "platform", "mcp")
POOL = "vecten-github"
PROVIDER = "github"
GITHUB_ISSUER = "https://token.actions.githubusercontent.com"
# Google refuses a longer `google.subject`, which here is GitHub's `sub` claim.
SUBJECT_MAX = 127
DEPLOY = "vecten-deploy"
PLAN = "vecten-plan"
CLOUD_ROOT = "gcp"
DNS_ROLE = "vectenDnsRecords"
DNS_ROLE_PERMISSIONS = (
    "dns.changes.create",
    "dns.changes.get",
    "dns.changes.list",
    "dns.managedZones.get",
    "dns.managedZones.list",
    "dns.resourceRecordSets.create",
    "dns.resourceRecordSets.delete",
    "dns.resourceRecordSets.get",
    "dns.resourceRecordSets.list",
    "dns.resourceRecordSets.update",
)
ACT_AS = "roles/iam.serviceAccountUser"
MINT_TOKENS = "roles/iam.serviceAccountTokenCreator"
FEDERATED = "roles/iam.workloadIdentityUser"
READ_SECRETS = "roles/secretmanager.secretAccessor"


@dataclass(frozen=True)
class Capability:
    """What the deploy account needs for one capability of a deploy identity.

    `project` roles are bound on the project; `accounts` roles on the host accounts, and
    `zone` ones on the DNS zone, each named for what the runbook and the tests show.
    """

    project: tuple[str, ...] = ()
    accounts: tuple[str, ...] = ()
    zone: tuple[str, ...] = ()


# One row for each of the AWS deploy role's, so a capability added on one cloud is seen on the
# other. An empty row is one this cloud needs no right for.
DEPLOY_CAPABILITIES: dict[str, Capability] = {
    "EC2 network": Capability(
        project=("roles/compute.admin", "roles/servicenetworking.networksAdmin")
    ),
    "EC2 compute and storage": Capability(project=("roles/compute.admin",)),
    "RDS": Capability(project=("roles/cloudsql.admin",)),
    "S3 state backend": Capability(project=("roles/storage.admin",)),
    "S3 artifacts": Capability(project=("roles/storage.admin",)),
    "Route 53": Capability(zone=(DNS_ROLE,)),
    "Secrets Manager and KMS": Capability(project=("roles/secretmanager.admin",)),
    # The host pulls its release from the bucket, so CI commands no VM.
    "Systems Manager": Capability(project=("roles/storage.admin",)),
    "CloudWatch Logs and STS": Capability(),
    "IAM": Capability(accounts=(ACT_AS,)),
}
DEPLOY_ROLES = tuple(sorted({r for c in DEPLOY_CAPABILITIES.values() for r in c.project}))
PLAN_ROLES = (
    "roles/cloudsql.viewer",
    # Reads the databases' private connection, which Compute Viewer does not.
    "roles/compute.networkViewer",
    "roles/compute.viewer",
    "roles/iam.securityReviewer",
    "roles/iam.serviceAccountViewer",
    "roles/secretmanager.viewer",
    "roles/storage.bucketViewer",
)
# Owner holds neither the values of secrets nor the objects of a bucket.
OPERATOR_ROLES = ("roles/secretmanager.admin", "roles/storage.admin")

# One permission of each deploy role, asked of Google as the deploy account.
DEPLOY_PROBES = (
    "cloudsql.instances.create",
    "compute.instances.create",
    "secretmanager.secrets.create",
    "servicenetworking.services.addPeering",
    "storage.buckets.create",
)
STEADY_ANSWERS = 3
SETTLE_POLL_SECONDS = 5
SETTLE_LIMIT_SECONDS = 300

DEPLOY_VARIABLES = ("VECTEN_GCP_PROVIDER", "VECTEN_GCP_SERVICE_ACCOUNT", "VECTEN_GCP_PROJECT")
_IMMUTABLE_SUBJECT = re.compile(r"repo:[^/@]+@(\d+)/[^/@]+@(\d+)")
_HOST_IN_STATE = re.compile(r'module\.host\["(' + "|".join(HOST_KEYS) + r')"\]')


def plan_variable_names(env: str) -> tuple[str, str, str]:
    """The plan job declares no environment, so it reads repository variables, one set per
    environment."""
    suffix = env.upper().replace("-", "_")
    return (
        f"VECTEN_GCP_PROVIDER_{suffix}",
        f"VECTEN_GCP_PLAN_SERVICE_ACCOUNT_{suffix}",
        f"VECTEN_GCP_PROJECT_{suffix}",
    )


def state_prefix(env: str, root: str) -> str:
    """The `prefix` of one root's `gcs` backend, which keeps `default.tfstate` and its lock
    `default.tflock` under it."""
    return f"{env}/{root}"


def hosts_of(components: Iterable[str], profile: str) -> dict[str, list[str]]:
    """The hosts the module declares, each with its components; mirrors its `host_components`."""
    ordered = [c for c in ("platform", "mcp") if c in set(components)]
    return {"main": ordered} if profile == "minimal" else {c: [c] for c in ordered}


def setup_host(hosts: Mapping[str, list[str]]) -> str:
    return next(h for h in ("main", "mcp", "platform") if h in hosts)


def account_email(project: str, account_id: str) -> str:
    return f"{account_id}@{project}.iam.gserviceaccount.com"


class Place(NamedTuple):
    """Where the environment keeps its records: a zone and the domain inside it."""

    project: str
    zone: str
    domain: str

    def holds(self, project: str, zone: str, record: str) -> bool:
        """Whether the record is at the domain or under it."""
        return (project, zone) == (self.project, self.zone) and (
            record == self.domain or record.endswith(f".{self.domain}")
        )


def place_facts(places: Iterable[Place]) -> dict[str, str]:
    """`places` as `cloud_ids` facts, whose values are plain identifiers: one key per part."""
    return {
        f"dns_place_{number}_{part}": value
        for number, place in enumerate(places, start=1)
        for part, value in place._asdict().items()
    }


def recorded_places(cloud_ids: Mapping[str, str]) -> list[Place]:
    found: list[Place] = []
    while parts := [
        cloud_ids.get(f"dns_place_{len(found) + 1}_{part}", "") for part in Place._fields
    ]:
        if not all(parts):
            return found
        found.append(Place(*parts))
    return found


def host_facts(hosts: Mapping[str, list[str]]) -> dict[str, str]:
    """`hosts` as `cloud_ids` facts: each host with its components, which decide its rights."""
    return {f"host_{host}": ".".join(components) for host, components in hosts.items()}


def recorded_hosts(cloud_ids: Mapping[str, str]) -> dict[str, list[str]]:
    """The hosts bootstrap gave accounts and rights to, each with its components."""
    return {h: cloud_ids[f"host_{h}"].split(".") for h in HOST_KEYS if cloud_ids.get(f"host_{h}")}


@dataclass(frozen=True)
class Target:
    """One environment as bootstrap sees it. `others` maps each other environment's name to the
    project its tfvars name; `operator` is the login as an IAM member."""

    project: str
    env: str
    region: str
    gcp_project: str
    domain: str
    dns_zone: str
    dns_zone_project: str
    branch: str
    subject_prefixes: tuple[str, ...]
    components: tuple[str, ...]
    profile: str
    operator: str
    others: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        longest = max((*self.deploy_subjects, *self.plan_subjects), key=len)
        if len(longest) > SUBJECT_MAX:
            raise Failure(
                ExitCode.REFUSED,
                f"GitHub signs in as {longest!r}, and Google accepts at most {SUBJECT_MAX} "
                "characters there; use a shorter repository or environment name",
            )

    @property
    def hosts(self) -> dict[str, list[str]]:
        return hosts_of(self.components, self.profile)

    @property
    def deploy_subjects(self) -> list[str]:
        return [f"{p}:environment:{self.env}" for p in self.subject_prefixes]

    @property
    def plan_subjects(self) -> list[str]:
        kinds = ("pull_request", f"ref:refs/heads/{self.branch}")
        return [f"{p}:{kind}" for p in self.subject_prefixes for kind in kinds]

    @property
    def repository_condition(self) -> str:
        """The provider's own check, on the numeric IDs, which a repository made again under
        the same name does not get."""
        for prefix in self.subject_prefixes:
            found = _IMMUTABLE_SUBJECT.fullmatch(prefix)
            if found:
                return (
                    f"assertion.repository_owner_id == '{found[1]}' && "
                    f"assertion.repository_id == '{found[2]}'"
                )
        raise Failure(ExitCode.INTERNAL, "no OIDC subject names the repository's numeric IDs")


@dataclass
class Ledger:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    restored: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.created or self.updated or self.restored or self.deleted)


@dataclass(frozen=True)
class Prepared:
    state_bucket: str
    cloud_ids: dict[str, str]
    environment_variables: dict[str, str]
    repository_variables: dict[str, str]
    report: dict[str, Any]


def operator_member() -> str:
    """The login bootstrap runs with, as an IAM member."""
    found = google_clients.credentials()
    email = getattr(found, "service_account_email", None)
    if isinstance(email, str) and "@" in email:
        return service_account(email)
    from google.auth.exceptions import GoogleAuthError
    from requests import RequestException

    try:
        response = google_clients.session().get(
            "https://openidconnect.googleapis.com/v1/userinfo", timeout=30
        )
        email = response.json().get("email") if response.ok else None
    except (GoogleAuthError, RequestException, ValueError) as exc:
        raise Failure(
            ExitCode.PREREQUISITE,
            f"Google did not say who is signed in ({type(exc).__name__}); run "
            "`gcloud auth application-default login` and retry",
        ) from None
    if not isinstance(email, str) or "@" not in email:
        raise Failure(
            ExitCode.PREREQUISITE,
            "the Google login names no email address; run "
            "`gcloud auth application-default login` with your own account and retry",
        )
    return f"user:{email}"


def _any_of(terms: Iterable[str]) -> str:
    return " || ".join(terms)


def domain_condition(domains: Iterable[str]) -> str:
    """`A` records at each domain and under it. The first term lets through what names no
    record, such as reading the zone."""
    ends = [
        f"resource.name.endsWith('{before}{domain}./A')"
        for domain in domains
        for before in ("/rrsets/", ".")
    ]
    return _any_of(["resource.type != 'dns.googleapis.com/ResourceRecordSet'", *ends])


def _covers(existing: Any, desired: Any) -> bool:
    """Whether every value `desired` names is already so in `existing`."""
    if isinstance(desired, dict):
        return isinstance(existing, dict) and all(
            _covers(existing.get(k), v) for k, v in desired.items()
        )
    # Google leaves out a field that holds its type's zero value.
    return existing == desired or (existing is None and desired in (False, ""))


class _Bootstrap:
    def __init__(self, api: Api, target: Target, recorded: Mapping[str, str]):
        self.api = api
        self.t = target
        self.recorded = recorded
        self.ledger = Ledger()
        self.number = ""
        self.labels = {"vecten_project": target.project, "vecten_env": target.env}
        self.bucket = gcp_bucket_name(target.project, target.env, "state", target.gcp_project)
        self.root = f"{RESOURCES}/projects/{target.gcp_project}"

    def email(self, account_id: str) -> str:
        return account_email(self.t.gcp_project, account_id)

    def member(self, account_id: str) -> str:
        return service_account(self.email(account_id))

    # --- checks before the first write ---------------------------------------------------------

    def check_project(self) -> dict:
        """The project, refused when it belongs to another environment."""
        name = self.t.gcp_project
        if not name:
            raise Failure(
                ExitCode.PREREQUISITE,
                f"deploy/envs/{self.t.env}.tfvars names no gcp_project; create a Google Cloud "
                "project for the environment, link it to a billing account and name its ID there",
            )
        for env, project in self.t.others.items():
            if project == name:
                raise Failure(
                    ExitCode.REFUSED,
                    f"deploy/envs/{env}.tfvars names the Google Cloud project {name} as well; "
                    "each environment needs a project of its own",
                    details={"environment": env, "gcp_project": name},
                )
        try:
            found = self.api.get(self.root)
        except GoogleError as error:
            if error.disabled_api:
                # Nothing tells whose project it is until its labels are read, so bootstrap may
                # not turn this API on itself.
                raise Failure(
                    ExitCode.PREREQUISITE,
                    f"the Cloud Resource Manager API is off in {name}, so vecten cannot see "
                    "whether another environment uses the project; nothing was changed. Turn it "
                    f"on with `gcloud services enable {PROJECT_API}.googleapis.com --project "
                    f"{name}`, wait a minute and run bootstrap again",
                    details={"gcp_project": name},
                ) from None
            if error.status not in (403, 404):
                raise
            found = None
        if found is None or found.get("state") != "ACTIVE":
            raise Failure(
                ExitCode.PREREQUISITE,
                f"your Google login cannot use the project {name}; check gcp_project in "
                f"deploy/envs/{self.t.env}.tfvars, and that you are Owner of an active project "
                "of that ID",
                details={"gcp_project": name},
            )
        labels = found.get("labels") or {}
        marks = {key: labels[key] for key in self.labels if key in labels}
        if any(self.labels[key] != value for key, value in marks.items()):
            raise Failure(
                ExitCode.REFUSED,
                f"the Google Cloud project {name} holds another environment, by its labels "
                f"{', '.join(f'{k}={v}' for k, v in marks.items())}; each environment needs a "
                "project of its own",
                details={"gcp_project": name, "labels": marks},
            )
        self.number = str(found["name"]).rpartition("/")[2]
        return found

    def find_zone(self) -> str:
        """The name of the public zone that holds `dns_zone`."""
        project, zone = self.t.dns_zone_project, self.t.dns_zone
        try:
            found = self.api.listed(
                f"{DNS}/projects/{project}/managedZones", "managedZones", {"dnsName": f"{zone}."}
            )
        except GoogleError as error:
            if error.status not in (403, 404):
                raise
            found = []
        names = [str(z["name"]) for z in found if z.get("visibility", "public") == "public"]
        if len(names) == 1:
            return names[0]
        problem = (
            f"holds {len(names)} public zones for {zone} ({', '.join(names)}); keep one"
            if names
            else f"holds no Cloud DNS zone {zone} your login can read; create it there and "
            "delegate it from the parent domain, or name its project as dns_zone_project in "
            f"deploy/envs/{self.t.env}.tfvars"
        )
        raise Failure(
            ExitCode.PREREQUISITE,
            f"the Google Cloud project {project} {problem}, then run bootstrap again",
            details={"dns_zone": zone, "project": project},
        )

    def find_bucket(self) -> dict | None:
        """The state bucket if it exists; refused when another project holds the name."""
        try:
            found = self.api.get(f"{STORAGE}/b/{self.bucket}")
        except GoogleError as error:
            if error.status != 403:
                raise
            found = {}
        if found is not None and str(found.get("projectNumber")) != self.number:
            raise Failure(
                ExitCode.REFUSED,
                f"the bucket name {self.bucket} is taken outside this project; bucket names are "
                "global and derived from the project and environment, so choose another "
                "environment name",
                details={"bucket": self.bucket},
            )
        return found

    # --- what the last deploy left -------------------------------------------------------------

    def state(self) -> dict:
        """The cloud root's Terraform state, empty before the first deploy.

        A second operator's right to read it comes from this run, so a refusal is waited out.
        Host accounts are deleted by what this returns, so only a missing object counts as empty.
        """
        key = quote(f"{state_prefix(self.t.env, CLOUD_ROOT)}/default.tfstate", safe="")
        url = f"{STORAGE}/b/{self.bucket}/o/{key}"
        started = self.api.clock()
        while True:
            try:
                found = self.api.get(url, {"alt": "media"})
            except GoogleError as error:
                waited = self.api.clock() - started
                if error.status != 403 or waited > SETTLE_LIMIT_SECONDS:
                    raise
                self.api.sleep(SETTLE_POLL_SECONDS)
                continue
            if found is None:
                return {}
            if not isinstance(found.get("resources"), list):
                raise Failure(
                    ExitCode.TOOL_FAILED,
                    f"the Terraform state in gs://{self.bucket} is not readable as one, so "
                    "vecten cannot tell which hosts and records exist; restore an earlier "
                    "version of the object, then run bootstrap again",
                    details={"bucket": self.bucket},
                )
            return found

    def earlier_places(self) -> list[Place]:
        """The places the last run recorded, less those whose zone is gone."""
        return [p for p in recorded_places(self.recorded) if self.api.get(_zone_url(p))]

    def places(self, zone: str, state: dict, earlier: list[Place]) -> list[Place]:
        """Where the deploy account may write records: the environment's place, and each earlier
        one the state still has a record in, so that the deploy after a move can remove it."""
        current = Place(self.t.dns_zone_project, zone, self.t.domain)
        records = [
            (str(a.get("project")), str(a.get("managed_zone")), str(a.get("name")).rstrip("."))
            for resource in state.get("resources") or []
            if resource.get("type") == "google_dns_record_set"
            for a in (i.get("attributes") or {} for i in resource.get("instances") or [])
        ]
        kept = [
            p
            for p in earlier
            if p != current
            and any(p.holds(*record) and not current.holds(*record) for record in records)
        ]
        return [current, *dict.fromkeys(kept)]

    # --- steps ---------------------------------------------------------------------------------

    def enabled(self, services: tuple[str, ...]) -> None:
        self.ledger.updated += [f"API {name}" for name in self.api.enable(services)]

    def enable_all(self) -> None:
        try:
            self.enabled(APIS)
        except GoogleError as error:
            if error.status not in (400, 403):
                raise
            raise Failure(
                ExitCode.PREREQUISITE,
                f"{error.message}: Google did not enable the APIs of {self.t.gcp_project}; link "
                "the project to a billing account, and run bootstrap as its Owner",
            ) from None

    def label_project(self, project: dict) -> None:
        labels = project.get("labels") or {}
        if not _covers(labels, self.labels):
            body = {"labels": {**labels, **self.labels}}
            answer = self.api.request("PATCH", self.root, body, {"updateMask": "labels"})
            self.api.finish(RESOURCES, answer)
            self.ledger.updated.append("project labels")

    def state_bucket(self, existing: dict | None) -> None:
        settings = {
            "labels": self.labels,
            "versioning": {"enabled": True},
            "iamConfiguration": {
                "uniformBucketLevelAccess": {"enabled": True},
                "publicAccessPrevention": "enforced",
            },
        }
        if existing is None:
            body = {"name": self.bucket, "location": self.t.region, **settings}
            self.api.request("POST", f"{STORAGE}/b", body, {"project": self.t.gcp_project})
            self.ledger.created.append(f"bucket {self.bucket}")
        elif not _covers(existing, settings):
            self.api.request("PATCH", f"{STORAGE}/b/{self.bucket}", settings)
            self.ledger.updated.append(f"bucket {self.bucket}")

    def role(self, project: str, role_id: str, title: str, permissions: tuple[str, ...]) -> str:
        """Create, restore or correct a custom role; its full name. Google keeps a deleted one
        under its ID for a time and refuses a second of that ID."""
        name = f"projects/{project}/roles/{role_id}"
        body = {"title": title, "stage": "GA", "includedPermissions": list(permissions)}
        found = self.api.get(f"{IAM}/{name}")
        if found is None:
            url = f"{IAM}/projects/{project}/roles"
            self.api.request("POST", url, {"roleId": role_id, "role": body})
            self.ledger.created.append(f"role {role_id}")
            return name
        if found.get("deleted"):
            self.api.request("POST", f"{IAM}/{name}:undelete", {})
            self.ledger.restored.append(f"role {role_id}")
        if sorted(found.get("includedPermissions") or []) != sorted(permissions):
            self.api.request("PATCH", f"{IAM}/{name}", body, {"updateMask": "includedPermissions"})
            self.ledger.updated.append(f"role {role_id}")
        return name

    @property
    def pools(self) -> str:
        return f"projects/{self.number}/locations/global/workloadIdentityPools"

    @property
    def provider_name(self) -> str:
        return f"{self.pools}/{POOL}/providers/{PROVIDER}"

    def _restored(self, name: str, label: str) -> None:
        self.api.finish(IAM, self.api.request("POST", f"{IAM}/{name}:undelete", {}))
        self.ledger.restored.append(label)

    def _untrust(self) -> None:
        """Let nobody act as the two accounts. A pool or provider that comes back still admits
        its old repository until the provider's condition is written, which can fail."""
        for account_id in (DEPLOY, PLAN):
            if self.api.get(self.account_url(account_id)):
                self.account_policy(account_id, [])

    def identity_pool(self) -> None:
        """The pool and its GitHub provider, with the provider's condition set before any
        account trusts the pool."""
        name = f"{self.pools}/{POOL}"
        pool = self.api.get(f"{IAM}/{name}")
        if pool is None:
            body = {"displayName": "vecten GitHub Actions"}
            url = f"{IAM}/{self.pools}"
            answer = self.api.request("POST", url, body, {"workloadIdentityPoolId": POOL})
            self.api.finish(IAM, answer)
            self.ledger.created.append("identity pool")
        elif pool.get("state") == "DELETED":
            self._untrust()
            self._restored(name, "identity pool")
        if pool is not None and pool.get("disabled"):
            self._untrust()
            self._patch(name, {"disabled": False}, "disabled", "identity pool")

        body = {
            "attributeMapping": {"google.subject": "assertion.sub"},
            "attributeCondition": self.t.repository_condition,
            "oidc": {"issuerUri": GITHUB_ISSUER},
            "disabled": False,
        }
        found = self.api.get(f"{IAM}/{self.provider_name}")
        if found is None:
            url = f"{IAM}/{name}/providers"
            answer = self._once_visible(
                lambda: self.api.request(
                    "POST", url, body, {"workloadIdentityPoolProviderId": PROVIDER}
                )
            )
            self.api.finish(IAM, answer)
            self.ledger.created.append("identity provider")
            return
        if found.get("state") == "DELETED":
            self._untrust()
            self._restored(self.provider_name, "identity provider")
        # A mapping, audience or signing key someone added would admit more than the condition says.
        oidc = found.get("oidc") or {}
        exact = found.get("attributeMapping") == body["attributeMapping"] and not (
            oidc.get("allowedAudiences") or oidc.get("jwksJson")
        )
        if not exact or not _covers(found, body):
            mask = "attributeMapping,attributeCondition,oidc,disabled"
            self._patch(self.provider_name, body, mask, "identity provider")

    def _patch(self, name: str, body: dict, mask: str, label: str) -> None:
        answer = self._once_visible(
            lambda: self.api.request("PATCH", f"{IAM}/{name}", body, {"updateMask": mask})
        )
        self.api.finish(IAM, answer)
        self.ledger.updated.append(label)

    def _once_visible(self, call: Any) -> dict:
        """Retry while Google does not find what an earlier step has just made or restored."""
        for _ in range(10):
            try:
                return call()
            except GoogleError as error:
                if error.status != 404:
                    raise
            self.api.sleep(3)
        return call()

    def account_url(self, account_id: str) -> str:
        project = self.t.gcp_project
        return f"{IAM}/projects/{project}/serviceAccounts/{self.email(account_id)}"

    def account(self, account_id: str, about: str) -> None:
        if self.api.get(self.account_url(account_id)) is None:
            url = f"{IAM}/projects/{self.t.gcp_project}/serviceAccounts"
            text = f"vecten {self.t.project} {self.t.env}: {about}"
            body = {"displayName": account_id, "description": text}
            self.api.request("POST", url, {"accountId": account_id, "serviceAccount": body})
            self.ledger.created.append(f"account {account_id}")

    def account_policy(self, account_id: str, grants: Collection[Grant]) -> bool:
        """Set who may act as the account, and nobody else: the account is vecten's own."""
        url = self.account_url(account_id)
        return update(
            lambda: self._once_visible(
                lambda: self.api.request("POST", f"{url}:getIamPolicy", {}, _VERSION_3)
            ),
            lambda policy: self.api.request("POST", f"{url}:setIamPolicy", {"policy": policy}),
            lambda current: set(grants),
            self.api.sleep,
        )

    def _policy(self, label: str, url: str, wanted: Collection[Grant], owned: set[str]) -> None:
        """Reconcile the policy of the project or of a zone."""
        asked = {"options": {"requestedPolicyVersion": 3}}
        if update(
            lambda: self.api.request("POST", f"{url}:getIamPolicy", asked),
            lambda policy: self.api.request("POST", f"{url}:setIamPolicy", {"policy": policy}),
            lambda current: reconciled(current, wanted, owned),
            self.api.sleep,
        ):
            self.ledger.updated.append(label)

    def bucket_policy(self, wanted: Collection[Grant], owned: set[str]) -> None:
        url = f"{STORAGE}/b/{self.bucket}/iam"
        if update(
            lambda: self.api.request("GET", url, None, {"optionsRequestedPolicyVersion": 3}),
            lambda policy: self.api.request("PUT", url, policy),
            lambda current: reconciled(current, wanted, owned),
            self.api.sleep,
        ):
            self.ledger.updated.append("bindings on the state bucket")

    # --- the bindings ----------------------------------------------------------------------------

    def secret_scopes(self, scopes: Iterable[str]) -> str:
        # Google names a secret by the project's number in a condition.
        prefix = gcp_secret_prefix(self.t.project, self.t.env)
        root = f"projects/{self.number}/secrets/{prefix}"
        return _any_of(f"resource.name.startsWith('{root}{scope}-')" for scope in scopes)

    def operator_grants(self) -> set[Grant]:
        return {Grant(role, self.t.operator) for role in OPERATOR_ROLES}

    def project_grants(self) -> set[Grant]:
        grants = {Grant(role, self.member(DEPLOY)) for role in DEPLOY_ROLES}
        grants |= {Grant(role, self.member(PLAN)) for role in PLAN_ROLES}
        grants |= self.operator_grants()
        hosts = self.t.hosts
        for host, components in hosts.items():
            agent, containers = gcp_host_accounts(host)
            grants.add(
                Grant(
                    READ_SECRETS,
                    self.member(containers),
                    f"{containers}-secrets",
                    self.secret_scopes(components),
                )
            )
            if host == setup_host(hosts):
                scopes = [scope_for("SETUP_")]
                grants.add(
                    Grant(
                        READ_SECRETS,
                        self.member(agent),
                        f"{agent}-setup",
                        self.secret_scopes(scopes),
                    )
                )
        return grants

    def state_grants(self) -> set[Grant]:
        """What a plan needs of the state: reading the environment's, and writing the lock."""
        objects = f"projects/_/buckets/{self.bucket}/objects/"
        listed = "api.getAttribute('storage.googleapis.com/objectListPrefix', '')"
        lock = f"{objects}{state_prefix(self.t.env, CLOUD_ROOT)}/default.tflock"
        folder = f"{self.t.env}/"
        plan = self.member(PLAN)
        return {
            Grant(
                "roles/storage.objectViewer",
                plan,
                "vecten-plan-state",
                f"resource.name.startsWith('{objects}{folder}') || {listed}.startsWith('{folder}')",
            ),
            Grant(
                "roles/storage.objectUser",
                plan,
                "vecten-plan-lock",
                f"resource.name == '{lock}'",
            ),
        }

    def subjects(self, names: Iterable[str]) -> set[Grant]:
        root = f"principal://iam.googleapis.com/{self.pools}/{POOL}/subject"
        return {Grant(FEDERATED, f"{root}/{name}") for name in names}

    # --- the deploy account's rights, as Google serves them --------------------------------------

    def _answers(self, deploy: Api, zone: Place) -> list[str]:
        """What the deploy account cannot do yet."""
        asked = {f"{self.root}:testIamPermissions": DEPLOY_PROBES}
        for host in self.t.hosts:
            url = self.account_url(gcp_host_accounts(host)[0])
            asked[f"{url}:testIamPermissions"] = ("iam.serviceAccounts.actAs",)
        asked[f"{_zone_url(zone)}:testIamPermissions"] = ("dns.managedZones.get",)
        missing = []
        for url, permissions in asked.items():
            try:
                doc = deploy.request("POST", url, {"permissions": list(permissions)})
            except GoogleError as error:
                if error.status not in (401, 403, 404):
                    raise
                doc = {}
            missing += sorted(set(permissions) - set(doc.get("permissions") or []))
        return missing

    def settle(self, zone: Place) -> list[str]:
        """Wait until the deploy account's rights answer several times in a row; the ones that
        do not within the limit.

        Only the account itself can ask, so the operator may act as it for as long as this takes.
        Its Owner role does not let them, and lets them grant it.
        """
        trust = self.subjects(self.t.deploy_subjects)
        started, steady, missing = self.api.clock(), 0, ["iam.serviceAccounts.getAccessToken"]
        deploy: Api | None = None
        self.account_policy(DEPLOY, trust | {Grant(MINT_TOKENS, self.t.operator)})
        try:
            while steady < STEADY_ANSWERS:
                if self.api.clock() - started > SETTLE_LIMIT_SECONDS:
                    return missing or ["steady answers"]
                deploy = deploy or self._as_deploy()
                missing = self._answers(deploy, zone) if deploy else missing
                steady = 0 if missing else steady + 1
                self.api.sleep(SETTLE_POLL_SECONDS)
        finally:
            self.account_policy(DEPLOY, trust)
        return []

    def _as_deploy(self) -> Api | None:
        url = f"{IAM_CREDENTIALS}/projects/-/serviceAccounts/{self.email(DEPLOY)}"
        body = {"scope": list(google_clients.SCOPES), "lifetime": "600s"}
        try:
            answer = self.api.request("POST", f"{url}:generateAccessToken", body)
        except GoogleError as error:
            if error.status not in (403, 404):
                raise
            return None
        return self.api.acting_with(str(answer["accessToken"]))


_VERSION_3 = {"options.requestedPolicyVersion": 3}


def _zone_url(place: Place) -> str:
    return f"{DNS}/projects/{place.project}/managedZones/{place.zone}"


def hosts_in_state(state: dict) -> set[str]:
    return {
        found[1]
        for resource in state.get("resources") or []
        if resource.get("instances")
        and (found := _HOST_IN_STATE.search(str(resource.get("module", ""))))
    }


def prepare(api: Api, target: Target, recorded: Mapping[str, str]) -> Prepared:
    """Create or reconcile everything bootstrap owns for `target`. `recorded` is the
    environment's `cloud_ids` from vecten.toml."""
    b = _Bootstrap(api, target, recorded)
    project = b.check_project()
    # The next two checks use these. Zones are looked up under this project's quota, whichever
    # project holds them.
    b.enabled(("dns", "storage"))
    zone = b.find_zone()
    bucket = b.find_bucket()

    b.enable_all()
    b.label_project(project)
    b.state_bucket(bucket)

    # An entry of a deleted account can come alive with a new account of its name, so such
    # entries go while the account does not exist.
    absent = {
        b.member(a)
        for a in (DEPLOY, PLAN, *(a for h in HOST_KEYS for a in gcp_host_accounts(h)))
        if api.get(b.account_url(a)) is None
    }
    b._policy("bindings on the project", b.root, b.operator_grants(), absent)
    b.bucket_policy([], absent)

    state = b.state()
    earlier = b.earlier_places()
    places = b.places(zone, state, earlier)
    zones: dict[str, list[Place]] = {}
    for place in places:
        zones.setdefault(_zone_url(place), []).append(place)
    left = sorted({_zone_url(p) for p in earlier} - set(zones))
    for url in (*zones, *left):
        b._policy("bindings on the DNS zone", url, [], absent)

    needed = set(target.hosts)
    leaving = [h for h in HOST_KEYS if h not in needed and h not in hosts_in_state(state)]
    hosts = [h for h in HOST_KEYS if h in needed]
    ci = {b.member(DEPLOY), b.member(PLAN)}
    gone = {b.member(a) for h in leaving for a in gcp_host_accounts(h)}
    owned = ci | gone | {b.member(a) for h in hosts for a in gcp_host_accounts(h)}

    b.identity_pool()
    b.account(DEPLOY, "applies Terraform and ships from GitHub Actions")
    b.account(PLAN, "plans pull requests from GitHub Actions")
    for host in hosts:
        agent, containers = gcp_host_accounts(host)
        b.account(agent, f"the agent on the {host} VM")
        b.account(containers, f"the containers on the {host} VM")

    b._policy("bindings on the project", b.root, b.project_grants(), owned)
    b.bucket_policy(b.state_grants(), owned)
    for url, held in zones.items():
        dns = b.role(held[0].project, DNS_ROLE, "Vecten DNS records", DNS_ROLE_PERMISSIONS)
        records = Grant(
            dns,
            b.member(DEPLOY),
            f"{DEPLOY}-records",
            domain_condition(p.domain for p in held),
        )
        reads = Grant("roles/dns.reader", b.member(PLAN))
        b._policy("bindings on the DNS zone", url, [records, reads], ci)
    for url in left:
        b._policy("bindings on the DNS zone", url, [], ci)

    trusts: dict[str, set[Grant]] = {
        DEPLOY: b.subjects(target.deploy_subjects),
        PLAN: b.subjects(target.plan_subjects),
    }
    for host in hosts:
        agent, containers = gcp_host_accounts(host)
        trusts[agent] = {Grant(ACT_AS, b.member(DEPLOY))}
        trusts[containers] = {Grant(MINT_TOKENS, b.member(agent))}
    for account_id, grants in trusts.items():
        if b.account_policy(account_id, grants):
            b.ledger.updated.append(f"who may act as {account_id}")

    # Their bindings went above, with `owned`.
    for host in leaving:
        for account_id in gcp_host_accounts(host):
            if b.member(account_id) not in absent:
                api.request("DELETE", b.account_url(account_id))
                b.ledger.deleted.append(f"account {account_id}")

    pending = b.settle(places[0]) if b.ledger else []
    provider = b.provider_name
    return Prepared(
        state_bucket=b.bucket,
        cloud_ids={
            "project": target.gcp_project,
            "project_number": b.number,
            **host_facts(target.hosts),
            "dns_zone": target.dns_zone,
            "dns_zone_name": zone,
            **place_facts(places),
        },
        environment_variables=dict(
            zip(DEPLOY_VARIABLES, (provider, b.email(DEPLOY), target.gcp_project), strict=True)
        ),
        repository_variables=dict(
            zip(
                plan_variable_names(target.env),
                (provider, b.email(PLAN), target.gcp_project),
                strict=True,
            )
        ),
        report={
            "gcp_project": target.gcp_project,
            "deploy_account": b.email(DEPLOY),
            "plan_account": b.email(PLAN),
            "hosts": hosts,
            "created": b.ledger.created,
            "updated": list(dict.fromkeys(b.ledger.updated)),
            "restored": b.ledger.restored,
            "deleted": b.ledger.deleted,
            "rights_pending": pending,
            "state_prefix": state_prefix(target.env, CLOUD_ROOT),
        },
    )
