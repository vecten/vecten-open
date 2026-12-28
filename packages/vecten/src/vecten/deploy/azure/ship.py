"""Shipping a bundle to one Azure host: Blob upload, managed Run Command, health poll, rollback.

The host's identity reads `bundles/<host>/*` from the environment's container; Run Command runs
the download, the extraction and the agent as root. The command's output and error go to blobs
under the host's first component prefix, written by the host's identity, because Azure keeps
only 4 KB of them inline (spike S4). Nothing here passes a secret in a script: a value the VM
needs travels as a protected parameter, which Azure keeps out of its logs and instance view.
"""

from __future__ import annotations

import json
import os
import secrets
import shlex
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

from vecten.deploy.aws.ship import (
    AGENT_ROLLED_BACK,
    FIRST_SHIP_WINDOW,
    SHIP_WINDOW,
    agent_line,
    agent_log,
)
from vecten.deploy.azure.arm import Arm, ArmError
from vecten.deploy.shipping import (
    HEALTH,
    agent_volumes,
    bundle_key,
    component_url,
    container_log_message,
    poll,
)
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider.environment import EnvironmentOutputs
from vecten_shared.storage.azure import AzureBlobStore, BlobLock, open_blob_store

VM_API = "2024-07-01"
RUN_API = "2024-07-01"
RELEASES = "/opt/vecten/releases"
INCOMING = "/opt/vecten/incoming"
# The ship that made the host's current release, which a retry of the same commit also sets,
# so a rollback can tell its own release from a later ship's.
INVOCATION_FILE = "/opt/vecten/ship-invocation"
# Every ship's release change and marker write, and every rollback's check and change, run
# holding this file's lock, so a rollback never sees a ship between its check and its change.
HOST_LOCK_FILE = "/opt/vecten/ship.lock"
# Takes the lock for good, then becomes `sh`, which keeps the descriptor; the kernel drops the
# lock when the commands end, however they end, so a killed command leaves none behind.
_HOLD_LOCK = (
    "import fcntl, os, sys\n"
    "fd = os.open(sys.argv[1], os.O_CREAT | os.O_WRONLY, 0o600)\n"
    "os.set_inheritable(fd, True)\n"
    "fcntl.flock(fd, fcntl.LOCK_EX)\n"
    "os.execvp('sh', ['sh', '-c', sys.argv[2]])"
)
SERVER_API = "2024-08-01"
RUN_TIMEOUT_SECONDS = 1800
# Run Command honours timeouts past 90 minutes (S4); about 40 MB/s of database on the smallest
# server makes four hours room for some 500 GB.
DUMP_TIMEOUT_SECONDS = 4 * 3600
SAS_LIFETIME = timedelta(hours=6)
BACKUPS_CONTAINER = "backups"
POLL_SECONDS = 5
# A VM Terraform just created refuses commands until its VM agent reports in, with a conflict
# or, once the request is accepted, a failed operation naming this code.
NOT_READY_WAIT_SECONDS = 600
NOT_READY_CODES = frozenset({"VMAgentStatusCommunicationError", "Conflict"})
TERMINAL = frozenset({"Succeeded", "Failed", "TimedOut", "Canceled"})
STORAGE_RESOURCE = "https%3A%2F%2Fstorage.azure.com%2F"
LOCKS = "locks"
LOCK_SECONDS = 60
LOCK_WAIT_SECONDS = RUN_TIMEOUT_SECONDS
# A new VM's role on its bundles can take minutes to reach Blob Storage after Terraform
# assigns it, so the download is tried this many times, this many seconds apart.
DOWNLOAD_ATTEMPTS = 30
DOWNLOAD_RETRY_SECONDS = 10
WAIT_FOR_USER_DATA = (
    "if command -v cloud-init >/dev/null 2>&1; then "
    "cloud-init status --wait >/dev/null 2>&1 && cloud_init=0 || cloud_init=$?; "
    'if [ "$cloud_init" -eq 1 ]; then '
    "echo 'vecten ship: cloud-init reported an error in user data; "
    "see /var/log/cloud-init-output.log on the host' >&2; exit 1; fi; fi"
)

sleep = time.sleep


class Execution(NamedTuple):
    state: str
    exit_code: int | None
    stderr: str


def host_client_id(arm: Arm, instance_id: str) -> str:
    """The client ID of the VM's one user-assigned identity, which signs everything it does."""
    vm = arm.get(instance_id, VM_API)
    if vm is None:
        raise Failure(
            ExitCode.REFUSED,
            f"VM {instance_id.rsplit('/', 1)[-1]} no longer exists, so it can run no command",
        )
    identities = list(((vm.get("identity") or {}).get("userAssignedIdentities") or {}).values())
    client = identities[0].get("clientId") if len(identities) == 1 else None
    if not isinstance(client, str) or not client:
        raise Failure(
            ExitCode.TOOL_FAILED,
            f"VM {instance_id.rsplit('/', 1)[-1]} has no single user-assigned identity; run "
            "`vecten deploy` to restore the one Terraform gives it",
        )
    return client


def _failed(step: str) -> str:
    return f"{{ echo {shlex.quote(f'vecten ship: {step} failed')} >&2; exit 1; }}"


def _under_host_lock(lines: list[str]) -> str:
    """One shell line running `lines` while holding the VM's ship lock."""
    body = "\n".join(["set -eu", *lines])
    return " ".join(
        ["python3 -c", shlex.quote(_HOLD_LOCK), shlex.quote(HOST_LOCK_FILE), shlex.quote(body)]
    )


def ship_script(bundle_url: str, client_id: str, commit: str, invocation: str) -> str:
    """POSIX sh, since Run Command runs its script with `sh`. Once the agent has made the
    release current, the host records `invocation` as the ship that did. The release is
    unpacked under the VM's ship lock too, since another ship's agent removes every release
    but the current and previous ones; the download, to a path of this ship's own, is not."""
    release = shlex.quote(f"{RELEASES}/{commit}")
    archive = shlex.quote(f"{INCOMING}/{commit}-{invocation}.tar.gz")
    token_url = (
        "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01"
        f"&resource={STORAGE_RESOURCE}&client_id={client_id}"
    )
    read_token = "python3 -c 'import json,sys; print(json.load(sys.stdin)[\"access_token\"])'"
    return "\n".join(
        [
            WAIT_FOR_USER_DATA,
            "set -eu",
            f"mkdir -p {INCOMING}",
            "attempt=1",
            f"until token=$(curl -fsS -H Metadata:true {shlex.quote(token_url)} | {read_token}) "
            f'&& curl -fsS -H "Authorization: Bearer $token" -H "x-ms-version: 2023-11-03" '
            f"-o {archive} {shlex.quote(bundle_url)}; do",
            f'  [ "$attempt" -lt {DOWNLOAD_ATTEMPTS} ] || {_failed("download")}',
            f"  attempt=$((attempt + 1)); sleep {DOWNLOAD_RETRY_SECONDS}",
            "done",
            _under_host_lock(
                [
                    f"mkdir -p {release}",
                    f"tar -xzf {archive} -C {release} --no-same-owner || {_failed('extract')}",
                    f"rm -f {archive}",
                    f"python3 {release}/.vecten/ship/apply.py ship --release {release}",
                    f"printf '%s\\n' {shlex.quote(invocation)} "
                    f"> {shlex.quote(INVOCATION_FILE + '.new')}",
                    f"mv {shlex.quote(INVOCATION_FILE + '.new')} {shlex.quote(INVOCATION_FILE)}",
                ]
            ),
        ]
    )


def rollback_script(commit: str, invocation: str) -> str:
    """The agent of the release that failed its poll points `current` back at `previous`, but
    only while the host still runs the release this ship made, `invocation` included: a later
    ship, even of the same commit, records its own, and its release is never undone."""
    release = shlex.quote(f"{RELEASES}/{commit}")
    current = shlex.quote(f"{RELEASES}/current")
    marker = shlex.quote(INVOCATION_FILE)
    other = shlex.quote(
        f"vecten ship: the host runs another ship than {invocation}; not rolled back"
    )
    return "\n".join(
        [
            "set -eu",
            _under_host_lock(
                [
                    f'[ "$(readlink -f {current})" = "$(readlink -f {release})" ] '
                    f'&& [ "$(cat {marker} 2>/dev/null)" = {shlex.quote(invocation)} ] '
                    f"|| {{ echo {other} >&2; exit 3; }}",
                    f"python3 {release}/.vecten/ship/apply.py rollback",
                ]
            ),
        ]
    )


def _state(command: dict | None) -> str:
    view = ((command or {}).get("properties") or {}).get("instanceView") or {}
    return str(view.get("executionState") or "")


def _wait_for_earlier(arm: Arm, vm: str) -> None:
    """Azure runs several commands on one VM at once (S4); vecten runs one at a time."""
    waited = 0
    while True:
        running = [
            c["name"]
            for c in arm.list(f"{vm}/runCommands?$expand=instanceView", RUN_API)
            if str(c.get("name", "")).startswith("vecten-") and _state(c) not in TERMINAL
        ]
        if not running:
            return
        if waited >= RUN_TIMEOUT_SECONDS:
            raise Failure(
                ExitCode.TOOL_FAILED,
                f"{', '.join(running)} still runs on VM {vm.rsplit('/', 1)[-1]} after "
                f"{RUN_TIMEOUT_SECONDS} s; wait for it and ship again",
            )
        sleep(POLL_SECONDS)
        waited += POLL_SECONDS


def run_command(
    arm: Arm,
    store: AzureBlobStore,
    vm: str,
    region: str,
    client_id: str,
    prefix: str,
    label: str,
    script: str,
    *,
    protected: dict[str, str] | None = None,
    timeout: int = RUN_TIMEOUT_SECONDS,
) -> Execution:
    """Run `script` on `vm` as a managed Run Command, wait for it, read its error output and
    delete the command, so commands never pile up on the VM."""
    _wait_for_earlier(arm, vm)
    # Two requests of one label in the same second must not share output blobs.
    name = f"vecten-{label}-{int(time.time())}-{secrets.token_hex(3)}"
    path = f"{vm}/runCommands/{name}"
    base = store.blob_url("")
    out_key, err_key = f"{prefix}/runs/{name}.out", f"{prefix}/runs/{name}.err"
    identity = {"clientId": client_id}
    properties: dict = {
        "source": {"script": script},
        "outputBlobUri": base + out_key,
        "errorBlobUri": base + err_key,
        "outputBlobManagedIdentity": identity,
        "errorBlobManagedIdentity": identity,
        "timeoutInSeconds": timeout,
        # Provisioning then completes as the script starts, and the instance view is polled
        # within the command's own timeout rather than the client's wait for an operation.
        "asyncExecution": True,
        "treatFailureAsDeploymentFailure": False,
    }
    if protected:
        properties["protectedParameters"] = [{"name": k, "value": v} for k, v in protected.items()]
    body = {"location": region, "properties": properties}
    # The delete runs whatever happens, including a create that failed or timed out, so no
    # command is left running or listed on the VM; a command never created deletes as a 404.
    try:
        waited = 0
        while True:
            try:
                arm.put(path, RUN_API, body)
                break
            except ArmError as exc:
                if (
                    exc.status != 409 and exc.error not in NOT_READY_CODES
                ) or waited >= NOT_READY_WAIT_SECONDS:
                    raise
                sleep(POLL_SECONDS * 3)
                waited += POLL_SECONDS * 3
        polls = 2 * timeout // POLL_SECONDS + 12
        for _ in range(polls):
            found = arm.get(f"{path}?$expand=instanceView", RUN_API)
            if found is None:
                raise Failure(
                    ExitCode.TOOL_FAILED,
                    f"Run Command {name} no longer exists on VM {vm.rsplit('/', 1)[-1]}",
                )
            state = _state(found)
            if state in TERMINAL:
                view = found["properties"]["instanceView"]
                raw = store.get(err_key) or b""
                return Execution(state, view.get("exitCode"), raw.decode("utf-8", "replace"))
            sleep(POLL_SECONDS)
        raise Failure(
            ExitCode.TOOL_FAILED,
            f"Run Command {name} did not finish within {polls * POLL_SECONDS} s",
        )
    finally:
        arm.delete(path, RUN_API)
        for key in (out_key, err_key):
            store.delete(key)


def _invocation_failure(host: str, run: Execution) -> Failure:
    line = agent_line(run.stderr)
    log = agent_log(run.stderr)
    message = f"shipping to host {host} failed ({run.state})"
    message = f"{message}: {line}" if line else message
    return Failure(
        ExitCode.TOOL_FAILED,
        message + container_log_message(log),
        details={
            "host": host,
            "status": run.state,
            "rolled_back": bool(line) and AGENT_ROLLED_BACK in line,
            "container_log": log,
        },
    )


def _caller() -> str:
    run = os.environ.get("GITHUB_RUN_ID")
    return f"workflow run {run}" if run else "a laptop"


@contextmanager
def host_lock(store: AzureBlobStore, host: str, purpose: str) -> Generator[BlobLock]:
    """Hold `locks/<host>` in the environment's container for one whole ship or dump, its
    health poll and any rollback included. Azure runs several commands on one VM at once
    (S4), and listing a VM's commands before creating one leaves a gap two callers share. No
    host identity reaches a `locks/` path, so only a CLI holds one."""
    since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    lock = store.exclusive(
        f"{LOCKS}/{host}", LOCK_SECONDS, {"holder": f"{purpose} by {_caller()}", "since": since}
    )
    waited = 0
    while not lock.acquire():
        if waited >= LOCK_WAIT_SECONDS:
            held = lock.holder()
            raise Failure(
                ExitCode.TOOL_FAILED,
                f"host {host} is still held by {held.get('holder', 'another run')} since "
                f"{held.get('since', 'an unknown time')}; wait for it to finish and run again",
                details={"host": host, "holder": held},
            )
        sleep(POLL_SECONDS * 3)
        waited += POLL_SECONDS * 3
    try:
        yield lock
    except Failure as exc:
        if lock.release():
            raise
        raise Failure(
            exc.code,
            f"{exc.message}; the lock on host {host} also lapsed meanwhile, so another run may "
            "have started there",
            details={**(exc.details or {}), "lock_lapsed": True},
        ) from None
    except BaseException:
        lock.release()
        raise
    if not lock.release():
        raise Failure(
            ExitCode.TOOL_FAILED,
            f"the lock on host {host} lapsed while the {purpose} ran, so another run may have "
            "started there; check the host's components and run again",
            details={"host": host},
        )


def first_ship(store: AzureBlobStore, host: str, commit: str) -> bool:
    """True when the container holds no bundle of this host from another commit."""
    own = bundle_key(host, commit)
    return not [k for k in store.list(f"bundles/{host}/") if k != own]


def ship_host(
    outputs: EnvironmentOutputs,
    host: str,
    bundle: Path,
    commit: str,
    client_id: str,
    *,
    prepare: Callable[[], None] = lambda: None,
) -> list[str]:
    """Upload `bundle`, run the agent on `host`, poll its components, roll back a failed poll;
    the orphaned service volumes the agent named. The host stays locked throughout, `prepare`
    included, which runs first."""
    store = open_blob_store(outputs.bucket)
    with host_lock(store, host, f"ship of {commit[:12]}") as lock:
        prepare()
        return _ship_locked(outputs, store, lock, host, bundle, commit, client_id)


def _ship_locked(
    outputs: EnvironmentOutputs,
    store: AzureBlobStore,
    lock: BlobLock,
    host: str,
    bundle: Path,
    commit: str,
    client_id: str,
) -> list[str]:
    arm = Arm()
    target = outputs.hosts[host]
    first = first_ship(store, host, commit)
    store.put_file(bundle_key(host, commit), bundle)
    prefix = target.components[0]
    # Names this ship on the host, so its rollback can tell it from a later ship of the commit.
    invocation = secrets.token_hex(8)
    script = ship_script(store.blob_url(bundle_key(host, commit)), client_id, commit, invocation)
    run = run_command(
        arm, store, target.instance_id, outputs.region, client_id, prefix, f"ship-{host}", script
    )
    if run.state != "Succeeded" or run.exit_code not in (0, None):
        raise _invocation_failure(host, run)
    window = FIRST_SHIP_WINDOW if first else SHIP_WINDOW
    for component in target.components:
        url = component_url(outputs, component)
        if poll(url, window, healthy=HEALTH[component].healthy):
            continue
        message = f"{component} did not answer healthy at {url} within {window} s; "
        log: list[str] = []
        if not lock.check():
            raise Failure(
                ExitCode.TOOL_FAILED,
                message + f"the lock on host {host} lapsed during the poll, so another run may "
                "have shipped there since; nothing was rolled back",
                details={"component": component, "host": host, "url": url, "rolled_back": False},
            )
        try:
            undo = run_command(
                arm,
                store,
                target.instance_id,
                outputs.region,
                client_id,
                prefix,
                f"rollback-{host}",
                rollback_script(commit, invocation),
            )
        except Failure as exc:
            # The poll failure is what the operator acts on; the rollback's own failure is
            # reported beside it.
            rolled_back = False
            message += f"rollback could not be sent: {exc.message}"
        else:
            rolled_back = undo.state == "Succeeded" and undo.exit_code in (0, None)
            log = agent_log(undo.stderr)
            if rolled_back:
                message += f"host {host} is back on its previous bundle"
            else:
                line = agent_line(undo.stderr)
                message += f"the rollback on host {host} failed too ({undo.state})"
                message += f": {line}" if line else ""
        raise Failure(
            ExitCode.TOOL_FAILED,
            message + container_log_message(log),
            details={
                "component": component,
                "host": host,
                "url": url,
                "rolled_back": rolled_back,
                "container_log": log,
            },
        )
    return agent_volumes(run.stderr)


def dump_script() -> str:
    # Run Command hands its protected parameter, VECTEN_DUMP_URLS, to the script's environment.
    return f"set -eu\npython3 {RELEASES}/current/.vecten/ship/apply.py dump"


def blob_sas_urls(account: str, container: str, paths: list[str], now: datetime) -> dict[str, str]:
    """One user-delegation SAS per blob, create and write only, signed with a key the
    operator's login obtains through Storage Blob Delegator: the setup host can write those
    blobs and nothing else, and can neither read nor delete a dump."""
    from azure.storage.blob import BlobSasPermissions, BlobServiceClient, generate_blob_sas

    from vecten_shared import azure_clients

    service = BlobServiceClient(
        f"https://{account}.blob.core.windows.net",
        credential=azure_clients.credential(),
        **azure_clients.client_options(),
    )
    start, expiry = now - timedelta(minutes=5), now + SAS_LIFETIME
    key = service.get_user_delegation_key(start, expiry)
    urls = {}
    for path in paths:
        sas = generate_blob_sas(
            account,
            container,
            path,
            user_delegation_key=key,
            permission=BlobSasPermissions(create=True, write=True),
            start=start,
            expiry=expiry,
            protocol="https",
        )
        urls[path] = f"https://{account}.blob.core.windows.net/{container}/{path}?{sas}"
    return urls


def final_dumps(
    outputs: EnvironmentOutputs,
    project: str,
    env: str,
    now: datetime,
    backups_account: str,
    server_paths: dict[str, str],
    *,
    on_created: Callable[[str], None],
    absent: list[str],
) -> list[str]:
    """Dump every database of every server still there into the backups account, through the
    setup host; the dumps' `az://` paths. A server already gone goes to `absent`.

    Refuses with exit 4, so destroy removes nothing, when the setup host cannot run the dump,
    the dump fails, or a dump it was asked for is missing or empty afterwards. The setup VM is
    asked for nothing when no server is left to dump.
    """
    arm = Arm()
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    names: dict[str, str] = {}
    for key in sorted(outputs.postgres):
        server = server_paths[key]
        if arm.get(server, SERVER_API) is None:
            absent.append(server.rsplit("/", 1)[-1])
            continue
        for database in outputs.postgres[key].databases:
            names[f"{key}-{database}.dump"] = f"{project}/{env}/{stamp}/{key}-{database}.dump"
        # A dump's grants name the instance's roles, which no database dump carries.
        names[f"{key}-roles.sql"] = f"{project}/{env}/{stamp}/{key}-roles.sql"
    if not names:
        return []
    setup = outputs.setup_host
    target = outputs.hosts[setup]
    # A destroy that stopped partway can leave a server behind with the VMs and the
    # environment's account gone, so the VM is looked up before the account is reached.
    try:
        client_id = host_client_id(arm, target.instance_id)
    except Failure as exc:
        raise Failure(
            ExitCode.REFUSED,
            f"the final dump on host {setup} could not run: {exc.message}; nothing was "
            "destroyed. If an earlier `vecten destroy` printed its final dumps before it "
            f"stopped, they hold the data, and `--delete-data {env}` finishes the destroy",
            details={"host": setup},
        ) from None
    store = open_blob_store(outputs.bucket)
    try:
        with host_lock(store, setup, "final dump"):
            urls = blob_sas_urls(backups_account, BACKUPS_CONTAINER, sorted(names.values()), now)
            run = run_command(
                arm,
                store,
                target.instance_id,
                outputs.region,
                client_id,
                target.components[0],
                f"dump-{setup}",
                dump_script(),
                protected={"VECTEN_DUMP_URLS": json.dumps({n: urls[p] for n, p in names.items()})},
                timeout=DUMP_TIMEOUT_SECONDS,
            )
    except Failure as exc:
        raise Failure(
            ExitCode.REFUSED,
            f"the final dump on host {setup} could not run: {exc.message}; nothing was destroyed",
            details={"host": setup},
        ) from None
    if run.state != "Succeeded" or run.exit_code not in (0, None):
        line = agent_line(run.stderr)
        raise Failure(
            ExitCode.REFUSED,
            f"the final dump on host {setup} failed ({run.state})"
            + (f": {line}" if line else "")
            + "; nothing was destroyed",
            details={"host": setup, "status": run.state},
        )
    backups = AzureBlobStore(backups_account, BACKUPS_CONTAINER, "")
    identifiers = []
    for name, path in sorted(names.items()):
        identifier = f"az://{backups_account}/{BACKUPS_CONTAINER}/{path}"
        if not backups.size(path):
            raise Failure(
                ExitCode.REFUSED,
                f"the final dump {name} is missing or empty at {identifier}; nothing was destroyed",
            )
        on_created(identifier)
        identifiers.append(identifier)
    return identifiers
