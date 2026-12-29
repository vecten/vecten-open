"""Shipping to hosts that pull, on the clouds without a run-command API that returns output.

CI never reaches into a VM. It uploads `bundles/<host>/<commit>.tar.gz` to the artifacts bucket
and rewrites `bundles/<host>/pointer.json`; the host's `vecten-watch.timer` reads the pointer,
ships the bundle with the release's own agent and writes
`<first component>/ship-status/<commit>.json` (`{ok, line, requested_at, running}`, `running`
naming the commit the host runs once the agent is done, after any rollback of its own). A status
counts only when its `requested_at` is the one CI wrote, since an earlier ship of the same commit
left a status of its own.

The pointer names the host's last good release between ships, because the next ship rolls back
to whatever it names: a rejected commit is replaced by the one the host reports running, and a
rejected first ship leaves no pointer at all.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from vecten.deploy import shipping
from vecten.deploy.shipping import HEALTH, bundle_key, component_url
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider.environment import EnvironmentOutputs
from vecten_shared.storage import ObjectStore

FIRST_SHIP_WINDOW = 900
SHIP_WINDOW = 600
STATUS_POLL_SECONDS = 10
REPORTED_LIMIT = 300
REDACTED = "***"
# The clause the agent appends to its line once it has put the previous release back.
AGENT_ROLLED_BACK = "; rolled back to "
_COMMIT = re.compile(r"[0-9a-f]{40}")
_UNPRINTABLE = re.compile(r"[^\x20-\x7e]")


class Bucket(ObjectStore, Protocol):
    """The artifacts bucket; deleting an absent object is no error."""

    def delete(self, key: str) -> None: ...


def pointer_key(host: str) -> str:
    return f"bundles/{host}/pointer.json"


def status_key(component: str, commit: str) -> str:
    return f"{component}/ship-status/{commit}.json"


def read_json(store: Bucket, key: str) -> Any:
    """The object's JSON, None when it is absent or holds no JSON."""
    body = store.get(key)
    try:
        return None if body is None else json.loads(body)
    except ValueError:
        return None


def read_pointer(store: Bucket, host: str) -> dict[str, Any] | None:
    doc = read_json(store, pointer_key(host))
    if not isinstance(doc, dict) or not _COMMIT.fullmatch(str(doc.get("commit", ""))):
        return None
    return doc


def write_pointer(store: Bucket, host: str, commit: str, *, force: bool) -> str:
    """Point `host` at `commit` and return the pointer's `requested_at`.

    `force` makes the watcher ship a commit it already runs, recreating its containers.
    """
    requested = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    _put_pointer(store, host, {"commit": commit, "requested_at": requested, "force": force})
    return requested


def _put_pointer(store: Bucket, host: str, doc: dict[str, Any]) -> None:
    store.put(pointer_key(host), json.dumps(doc).encode("utf-8"))


def restore_pointer(
    store: Bucket, host: str, previous: dict[str, Any] | None, *, new_server: bool
) -> None:
    """Point `host` back at the commit a ship replaced, so the pointer names the last good
    release.

    The pointer gets a new request, because the watcher records a request as handled only once
    its status is written: after a lost status it still holds the replaced pointer as handled.
    With a new one it ships nothing when it runs that commit and ships it back otherwise. A
    server that may be new gets the replaced pointer unchanged, which its watcher skips as
    meant for the server it replaced.
    """
    if previous is None:
        store.delete(pointer_key(host))
    elif new_server:
        _put_pointer(store, host, previous)
    else:
        write_pointer(store, host, str(previous["commit"]), force=False)


def last_good(status: dict[str, Any], rejected: str, previous: dict[str, Any] | None) -> str | None:
    """The release to point a host back at once `rejected` failed on it: the commit its watcher
    reports running, else the one the pointer named before; never `rejected` itself."""
    running = str(status.get("running") or "")
    if _COMMIT.fullmatch(running) and running != rejected:
        return running
    if previous is not None and previous["commit"] != rejected:
        return str(previous["commit"])
    return None


def reported_line(status: dict[str, Any], known: set[str]) -> str:
    """The watcher's line, printable, without any value read in this run, at most 300
    characters: the VM's output is not trusted."""
    line = _UNPRINTABLE.sub(" ", str(status.get("line") or "")).strip()
    for value in sorted((v for v in known if v), key=len, reverse=True):
        line = line.replace(value, REDACTED)
    return line[:REPORTED_LIMIT]


@dataclass(frozen=True)
class PullShip:
    """Ships to the hosts of one environment.

    `no_answer` says why a watcher may not have answered within the window it is given, and
    `prepare` runs before a host's pointer moves.
    """

    store: Bucket
    outputs: EnvironmentOutputs
    known_values: Callable[[], set[str]]
    no_answer: Callable[[int], str]
    prepare: Callable[[], None]
    sleep: Callable[[float], None]
    clock: Callable[[], float]
    poll: Callable[..., bool]

    def wait_status(
        self, component: str, commit: str, requested: str, window: int
    ) -> dict[str, Any] | None:
        """The status the watcher wrote for the pointer `requested`; None after `window` s."""
        deadline = self.clock() + window
        while True:
            doc = read_json(self.store, status_key(component, commit))
            if (
                isinstance(doc, dict)
                and doc.get("requested_at") == requested
                and isinstance(doc.get("ok"), bool)
            ):
                return doc
            if self.clock() >= deadline:
                return None
            self.sleep(STATUS_POLL_SECONDS)

    def ship_host(
        self, host: str, bundle: Path, commit: str, *, first: bool, new_server: bool
    ) -> list[str]:
        """Upload `bundle`, point `host` at it, wait for its watcher, poll its components and
        point it back at the previous commit when a poll fails; the orphaned service volumes
        the watcher reported.

        A failed agent run is not rolled back from here: the agent restores the previous release
        itself when it fails after its swap, and its line says so. Only the pointer moves back, to
        the last good release, and CI waits for that only when the host does not run it already.
        A ship that times out, or a first ship whose poll fails, leaves the pointer as it found it.

        `first` gives the host the first-ship window whatever its pointer says, and `new_server`
        says its watcher skips the pointer of a server it replaced.
        """
        store = self.store
        target = self.outputs.hosts[host]
        component = target.components[0]
        previous = read_pointer(store, host)
        window = SHIP_WINDOW if previous and not first else FIRST_SHIP_WINDOW
        store.put_file(bundle_key(host, commit), bundle)
        # Without a pointer the host's release is unknown: a first ship whose poll failed left
        # `commit` running, and only `force` makes the watcher ship it again.
        force = previous is None or previous["commit"] == commit
        self.prepare()
        requested = write_pointer(store, host, commit, force=force)
        status = self.wait_status(component, commit, requested, window)
        if status is None:
            restore_pointer(store, host, previous, new_server=new_server)
            if previous is None:
                pointer = "the pointer is removed"
            else:
                pointer = (
                    f"the pointer is back on {previous['commit']}, which a watcher still shipping "
                    f"{commit} ships after it"
                )
            raise Failure(
                ExitCode.TOOL_FAILED,
                f"host {host}: the watcher did not pick up bundle {commit} within {window} s; "
                f"{self.no_answer(window)}; {pointer}",
                details={"host": host, "commit": commit},
            )
        if not status["ok"]:
            line = reported_line(status, self.known_values())
            logged = status.get("log")
            log = shipping.log_excerpt(
                logged if isinstance(logged, list) else [], self.known_values()
            )
            message = f"shipping to host {host} failed"
            if line:
                message += f": {line}"
            rolled_back = AGENT_ROLLED_BACK in line
            good = last_good(status, commit, previous)
            if good is None:
                store.delete(pointer_key(host))
            elif good == status.get("running"):
                write_pointer(store, host, good, force=False)
            else:
                # The host does not run `good`, so this pointer makes its watcher ship it.
                rolled_back, outcome = self._point_back(host, component, good, False)
                message += f"; {outcome}"
            raise Failure(
                ExitCode.TOOL_FAILED,
                message + shipping.container_log_message(log),
                details={"host": host, "rolled_back": rolled_back, "container_log": log},
            )
        for name in target.components:
            url = component_url(self.outputs, name)
            if self.poll(url, window, healthy=HEALTH[name].healthy):
                continue
            message = f"{name} did not answer healthy at {url} within {window} s; "
            rolled_back = False
            if previous is None:
                store.delete(pointer_key(host))
                message += f"host {host} has no earlier release to roll back to"
            else:
                back = str(previous["commit"])
                # The rollback ships a release the watcher may already run: the one that failed
                # its poll, when this ship re-shipped it.
                rolled_back, outcome = self._point_back(host, component, back, back == commit)
                message += outcome
            raise Failure(
                ExitCode.TOOL_FAILED,
                message,
                details={"component": name, "host": host, "url": url, "rolled_back": rolled_back},
            )

        volumes = status.get("volumes")
        return shipping.volume_names(volumes) if isinstance(volumes, list) else []

    def _point_back(self, host: str, component: str, back: str, force: bool) -> tuple[bool, str]:
        """Point `host` at `back`, wait for its watcher, and say whether it is back on it.

        A rollback that fails leaves the pointer on `back`: no release is known to work there.
        """
        requested = write_pointer(self.store, host, back, force=force)
        undone = self.wait_status(component, back, requested, SHIP_WINDOW)
        if undone is None:
            return False, (
                f"the watcher on host {host} did not pick up the rollback to {back} "
                f"within {SHIP_WINDOW} s"
            )
        if undone["ok"]:
            return True, f"host {host} is back on {back}"
        line = reported_line(undone, self.known_values())
        return False, f"the rollback on host {host} failed too: {line}"
