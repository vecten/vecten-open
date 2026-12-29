"""Shipping to Scaleway hosts by pull, and handing each host its key.

Scaleway has no run-command API, so CI never reaches into a VM: `vecten.deploy.pull_ship`
describes how a host pulls its release. A server that replaced another skips a pointer stamped
before it held its key.

A host's key reaches it once, through its instance metadata: `deploy` sets the user data entry
`vecten-key`, waits for the watcher's `<first component>/key-ack/<sha256(access key)>.json`,
then deletes the entry, because the provider reads every user data entry into Terraform state
on refresh. Instances API paths, from the Scaleway Go SDK
(`scaleway-sdk-go/api/instance/v1/server_utils.go`), which the provider uses:

- `GET /instance/v1/zones/{zone}/servers/{server_id}` (its `creation_date`);
- `GET /instance/v1/zones/{zone}/servers/{server_id}/user_data`, which lists the entries'
  keys and not their values (`ListServerUserData`);
- `PATCH /instance/v1/zones/{zone}/servers/{server_id}/user_data/{key}`, the value as a
  `text/plain` body;
- `DELETE /instance/v1/zones/{zone}/servers/{server_id}/user_data/{key}`.
"""

from __future__ import annotations

import json
import tempfile
import time
import uuid
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from vecten import git_extensions
from vecten.deploy import pull_ship, shipping
from vecten.deploy.bundle import (
    build_host_bundle,
    prepare_bundle_metadata,
)
from vecten.deploy.names import name_prefix
from vecten.deploy.pull_ship import FIRST_SHIP_WINDOW
from vecten.deploy.pull_ship import SHIP_WINDOW as SHIP_WINDOW
from vecten.deploy.pull_ship import STATUS_POLL_SECONDS as STATUS_POLL_SECONDS
from vecten.deploy.pull_ship import pointer_key as pointer_key
from vecten.deploy.scaleway import clients
from vecten.deploy.scaleway.bootstrap import (
    HOST_KEY_SCOPE,
    ack_key,
    find_secret,
    host_key_name,
    read_latest,
)
from vecten.deploy.scaleway.clients import ApiError, s3_errors, s3_failure, s3_missing, s3_status
from vecten.deploy.shipping import ship_order
from vecten_shared.config import VectenConfig
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider.environment import EnvironmentOutputs
from vecten_shared.provider.scaleway import scaleway_secret_path

if TYPE_CHECKING:
    from vecten.deploy.scaleway import ScalewayProvider

KEY_ACK_WINDOW = 900
KEY_POLL_SECONDS = 10
KEY_ENTRY = "vecten-key"
# No host may reach a `locks/` path, so only a CLI holds the lock.
SECRETS_LOCK = "locks/airflow-secrets"
SECRETS_LOCK_WINDOW = 120
SECRETS_LOCK_POLL_SECONDS = 3
SERVER_PAGE = 100

sleep = time.sleep
clock = time.monotonic
poll = shipping.poll


def zone_of(region: str) -> str:
    return f"{region}-1"


def _create_lock(s3: Any, bucket: str, holder: str) -> bool:
    """Create the lock object; False when another run's is there."""
    body = json.dumps({"holder": holder}).encode("utf-8")
    try:
        s3.put_object(Bucket=bucket, Key=SECRETS_LOCK, Body=body, IfNoneMatch="*")
    except s3_errors() as exc:
        if s3_status(exc)[1] not in (409, 412):
            raise s3_failure(f"PutObject of {SECRETS_LOCK}", exc) from None
        # A retry after a lost answer is refused by the object the first try created.
        found = pull_ship.read_json(S3Bucket(s3, bucket), SECRETS_LOCK)
        return isinstance(found, dict) and found.get("holder") == holder
    return True


@contextmanager
def secrets_lock(s3: Any, bucket: str) -> Generator[None]:
    """Hold the one lock under which Airflow's secrets are generated.

    It never lapses: a run that took over from a slow one could write a second set of keys.
    """
    holder = uuid.uuid4().hex
    deadline = clock() + SECRETS_LOCK_WINDOW
    while not _create_lock(s3, bucket, holder):
        if clock() >= deadline:
            raise Failure(
                ExitCode.TOOL_FAILED,
                f"another ship has been generating Airflow's secrets for {SECRETS_LOCK_WINDOW} s, "
                f"or one stopped before it finished; when no other ship is running, delete "
                f"s3://{bucket}/{SECRETS_LOCK} and ship again",
                details={"bucket": bucket, "key": SECRETS_LOCK},
            )
        sleep(SECRETS_LOCK_POLL_SECONDS)
    try:
        yield
    finally:
        try:
            s3.delete_object(Bucket=bucket, Key=SECRETS_LOCK)
        except s3_errors() as exc:
            raise s3_failure(f"DeleteObject of {SECRETS_LOCK}", exc) from None


def ensure_airflow_secrets(plane: ScalewayProvider, s3: Any, bucket: str) -> None:
    """Generate Airflow's unset secrets, one run at a time; a run that waited finds them set."""
    if shipping.unset_airflow_secrets(plane):
        with secrets_lock(s3, bucket):
            shipping.ensure_airflow_secrets(plane)


def status_key(component: str, commit: str) -> str:
    return f"{component}/ship-status/{commit}.json"


@dataclass(frozen=True)
class S3Bucket:
    """The artifacts bucket as `pull_ship` uses it, under the deploy key."""

    s3: Any
    bucket: str

    def get(self, key: str) -> bytes | None:
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except s3_errors() as exc:
            if s3_missing(exc):
                return None
            raise s3_failure(f"GetObject of {key}", exc) from None

    def put(self, key: str, data: bytes) -> None:
        try:
            self.s3.put_object(
                Bucket=self.bucket, Key=key, Body=data, ContentType="application/octet-stream"
            )
        except s3_errors() as exc:
            raise s3_failure(f"PutObject of {key}", exc) from None

    def put_file(self, key: str, path: Path) -> None:
        try:
            with path.open("rb") as handle:
                self.s3.put_object(Bucket=self.bucket, Key=key, Body=handle)
        except s3_errors() as exc:
            raise s3_failure(f"PutObject of {key}", exc) from None

    def delete(self, key: str) -> None:
        try:
            self.s3.delete_object(Bucket=self.bucket, Key=key)
        except s3_errors() as exc:
            raise s3_failure(f"DeleteObject of {key}", exc) from None


# --- ship -----------------------------------------------------------------------------------


def ship_hosts(
    plane: ScalewayProvider,
    project_root: Path,
    config: VectenConfig,
    env: str,
    outputs: EnvironmentOutputs,
    commit: str,
    keyed: frozenset[str] = frozenset(),
    sources: Mapping[str, Path] | None = None,
) -> list[str]:
    """Build and ship one bundle per host, setup host first; stops at the first failure.

    A host in `keyed` was handed its key in this run, so its server may be new and still
    booting: it gets the first-ship window whatever its pointer says. `sources` holds the git
    sources already fetched and checked, by name; without it they are fetched here.
    """
    metadata = prepare_bundle_metadata(
        project_root,
        config,
        commit,
        with_mcp=any("mcp" in host.components for host in outputs.hosts.values()),
    )
    s3 = plane.storage("project")
    shipped: list[str] = []
    plane.orphaned_volumes = {}
    with tempfile.TemporaryDirectory(prefix="vecten-bundles-") as tmp:
        if sources is None:
            # Every source is fetched and checked before any host changes.
            sources = git_extensions.write_sources(project_root, config, Path(tmp) / "sources")
        authorities = plane.postgres_authorities(outputs)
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
            plane.orphaned_volumes[host] = ship_host(
                plane, s3, outputs, host, bundle, commit, first=host in keyed
            )
            shipped.append(host)
    return shipped


def ship_host(
    plane: ScalewayProvider,
    s3: Any,
    outputs: EnvironmentOutputs,
    host: str,
    bundle: Path,
    commit: str,
    *,
    first: bool = False,
) -> list[str]:
    """Ship `bundle` to `host` through its watcher; the orphaned service volumes it reported."""

    def prepare() -> None:
        if "platform" in outputs.hosts[host].components:
            # The host's key cannot write these, so they exist before its agent looks for them.
            ensure_airflow_secrets(plane, s3, outputs.bucket)

    def no_answer(window: int) -> str:
        if window == FIRST_SHIP_WINDOW:
            # A server with no release skips a pointer stamped before its key acknowledgement,
            # and CI's clock stamps the one while the VM's clock stamps the other.
            causes = (
                "the VM may still be booting, its clock may run ahead of this machine's, or it "
                "may not hold its key yet"
            )
        else:
            causes = "the VM may still be booting or may not hold its key yet"
        return f"{causes}, which `vecten deploy --env {plane.env}` places"

    return pull_ship.PullShip(
        store=S3Bucket(s3, outputs.bucket),
        outputs=outputs,
        status_key=lambda host, commit: status_key(outputs.hosts[host].components[0], commit),
        known_values=plane.known_values,
        no_answer=no_answer,
        prepare=prepare,
        sleep=sleep,
        clock=clock,
        poll=poll,
    ).ship_host(host, bundle, commit, first=first, new_server=first)


# --- keys -----------------------------------------------------------------------------------


def _created(instances: Any, host: str, server_id: str) -> datetime:
    """When the server was created; refuses when Scaleway names no usable time, since the
    acknowledgement check needs it."""
    doc = instances.request("GET", f"/servers/{quote(server_id, safe='')}")
    stamp = (doc.get("server") or {}).get("creation_date")
    try:
        created = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        created = None
    if created is None or created.tzinfo is None:
        raise Failure(
            ExitCode.TOOL_FAILED,
            f"Scaleway gave server {server_id} (host {host}) no creation date with a time zone, "
            "so it is unknown whether that server holds its key; nothing was placed",
            details={"host": host, "server": server_id},
        )
    return created


def _acked_since(s3: Any, bucket: str, key: str, created: datetime) -> bool:
    """Whether the acknowledgement `key` exists and was written after the server booted.

    An older one came from a server this one replaced, which held the same key.
    """
    try:
        head = s3.head_object(Bucket=bucket, Key=key)
    except s3_errors() as exc:
        if s3_missing(exc):
            return False
        raise s3_failure("HeadObject of a key acknowledgement", exc) from None
    written = head.get("LastModified")
    return isinstance(written, datetime) and written >= created


def _await_acks(s3: Any, bucket: str, waiting: dict[str, tuple[str, datetime]]) -> list[str]:
    """The hosts among `waiting` that wrote no acknowledgement within the window."""
    deadline = clock() + KEY_ACK_WINDOW
    left = dict(waiting)
    while True:
        for host, (key, created) in list(left.items()):
            if _acked_since(s3, bucket, key, created):
                del left[host]
        if not left or clock() >= deadline:
            return sorted(left)
        sleep(KEY_POLL_SECONDS)


def _remove_entries(instances: Any, servers: dict[str, str]) -> list[str]:
    """Delete `vecten-key` from each host's user data; returns the hosts where it may stay."""
    stuck: list[str] = []
    for host, server_id in servers.items():
        try:
            instances.request(
                "DELETE", f"/servers/{quote(server_id, safe='')}/user_data/{KEY_ENTRY}"
            )
        except ApiError as error:
            if error.status != 404:
                stuck.append(f"{host} ({error.message.rsplit(': ', 1)[-1]})")
        except Failure as failure:
            stuck.append(f"{host} ({failure.message})")
    return stuck


def _stuck_failure(stuck: list[str]) -> Failure:
    return Failure(
        ExitCode.TOOL_FAILED,
        f"the {KEY_ENTRY} user data entry may remain on {', '.join(stuck)}; delete it "
        "before the next Terraform run, which would copy it into state",
        details={"hosts": [s.split(" ", 1)[0] for s in stuck]},
    )


def environment_servers(plane: ScalewayProvider, instances: Any) -> dict[str, str]:
    """The environment's servers by name: those in its resources project that carry its
    `vecten:env=<env>` tag and the `<name prefix>-` the module names them with.

    `GET /instance/v1/zones/{zone}/servers?project=&tags=&page=&per_page=` lists them
    (Scaleway Go SDK `ListServers`); `tags` matches servers carrying every tag named.
    """
    prefix = f"{name_prefix(plane.config().project.name, plane.env)}-"
    tag = f"vecten:env={plane.env}"
    params: dict[str, Any] = {"project": plane.cloud_id("project"), "tags": tag}
    found: dict[str, str] = {}
    page = 1
    while True:
        doc = instances.request(
            "GET", "/servers", params={**params, "page": page, "per_page": SERVER_PAGE}
        )
        batch = [s for s in doc.get("servers") or [] if isinstance(s, dict)]
        for server in batch:
            name, sid = str(server.get("name") or ""), server.get("id")
            if sid and name.startswith(prefix) and tag in (server.get("tags") or []):
                found[name] = str(sid)
        total = doc.get("total_count")
        seen = (page - 1) * SERVER_PAGE + len(batch)
        if len(batch) < SERVER_PAGE or (isinstance(total, int) and seen >= total):
            return found
        page += 1


def clear_leftover_keys(plane: ScalewayProvider) -> list[str]:
    """Delete `vecten-key` from every server of the environment, a missing entry counting
    as clean; returns the servers asked. A first deploy finds no server and asks none."""
    instances = clients.client("instance", zone_of(plane.region()))
    servers = environment_servers(plane, instances)
    stuck = _remove_entries(instances, servers)
    if stuck:
        raise _stuck_failure(stuck)
    return sorted(servers)


def servers_holding_keys(plane: ScalewayProvider) -> list[str]:
    """The names of the environment's servers whose user data lists `vecten-key`; reads the
    entries' keys only and changes nothing. A server gone by the time it is asked counts as
    clean, and a first deploy finds no server."""
    instances = clients.client("instance", zone_of(plane.region()))
    holding: list[str] = []
    for name, server_id in sorted(environment_servers(plane, instances).items()):
        try:
            doc = instances.request("GET", f"/servers/{quote(server_id, safe='')}/user_data")
        except ApiError as error:
            if error.status == 404:
                continue
            raise
        if KEY_ENTRY in (doc.get("user_data") or []):
            holding.append(name)
    return holding


def place_vm_keys(plane: ScalewayProvider, outputs: EnvironmentOutputs) -> list[str]:
    """Give each host whose server has not acknowledged its current key that key, through
    the `vecten-key` user data entry, and take the entry away again; returns the hosts given
    one, setup host first.

    Every host's key is read before the first is placed, so a missing one refuses with
    nothing placed. Every host's entry is deleted at the end, whatever happened, so none is
    left for a later refresh to copy into Terraform state.
    """
    env = plane.env
    project_id = plane.cloud_id("project")
    secrets = clients.client("secret-manager", outputs.region)
    instances = clients.client("instance", zone_of(outputs.region))
    s3 = plane.storage("project")
    path = scaleway_secret_path(plane.config().project.name, env, HOST_KEY_SCOPE)
    order = ship_order(outputs)
    keys: dict[str, str] = {}
    for host in order:
        name = host_key_name(host)
        sid = find_secret(secrets, project_id, path, name)
        value = read_latest(secrets, sid) if sid else None
        if not value or ":" not in value:
            raise Failure(
                ExitCode.PREREQUISITE,
                f"host {host} has no key at {path}/{name}; run `vecten bootstrap --env {env}`",
            )
        plane.remember(value)
        keys[host] = value
    servers = {host: outputs.hosts[host].instance_id for host in order}
    waiting: dict[str, tuple[str, datetime]] = {}
    placed: list[str] = []
    missing: list[str] = []
    failed: BaseException | None = None
    try:
        for host in order:
            created = _created(instances, host, servers[host])
            access = keys[host].split(":", 1)[0]
            ack = ack_key(outputs.hosts[host].components[0], access)
            if not _acked_since(s3, outputs.bucket, ack, created):
                waiting[host] = (ack, created)
        for host in waiting:
            instances.request(
                "PATCH",
                f"/servers/{quote(servers[host], safe='')}/user_data/{KEY_ENTRY}",
                data=keys[host],
            )
            placed.append(host)
        if waiting:
            missing = _await_acks(s3, outputs.bucket, waiting)
    except BaseException as exc:
        failed = exc
    stuck = _remove_entries(instances, servers)
    if stuck:
        raise _stuck_failure(stuck) from failed
    if failed is not None:
        raise failed
    if missing:
        raise Failure(
            ExitCode.TOOL_FAILED,
            f"host {', '.join(missing)} did not acknowledge its Scaleway key within "
            f"{KEY_ACK_WINDOW} s; the key was taken back out of its metadata. Check that the VM "
            f"runs and its vecten-watch.timer is active, then run `vecten deploy --env {env}` "
            "again",
            details={"hosts": missing},
        )
    return placed
