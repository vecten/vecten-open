"""Shipping to hosts that pull, on the clouds without a run-command API that returns output.

CI never reaches into a VM. It uploads `bundles/<host>/<commit>.tar.gz` to the artifacts bucket
and rewrites `bundles/<host>/pointer.json`; the host's `vecten-watch.timer` reads the pointer,
ships the bundle with the release's own agent and writes a status object, whose key depends on
the cloud (`{ok, line, requested_at, running}`, `running` naming the commit the host runs once
the agent is done, after any rollback of its own). A status counts only when its `requested_at`
is the one CI wrote, since an earlier ship of the same commit left a status of its own.

The pointer names the host's last good release between ships, because the next ship rolls back
to whatever it names. Only a release whose components answered healthy stays there: after a
rejected commit the pointer goes back to the one before, whatever the host reports running, and a
rejected first ship leaves no pointer at all.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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
_REQUESTED = "%Y-%m-%dT%H:%M:%S.%fZ"
_COMMIT = re.compile(r"[0-9a-f]{40}")
_UNPRINTABLE = re.compile(r"[^\x20-\x7e]")


class Bucket(ObjectStore, Protocol):
    """The artifacts bucket; deleting an absent object is no error."""

    def delete(self, key: str) -> None: ...


def pointer_key(host: str) -> str:
    return f"bundles/{host}/pointer.json"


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
    requested = datetime.now(UTC).strftime(_REQUESTED)
    _put_pointer(store, host, {"commit": commit, "requested_at": requested, "force": force})
    return requested


def _put_pointer(store: Bucket, host: str, doc: dict[str, Any]) -> None:
    store.put(pointer_key(host), json.dumps(doc).encode("utf-8"))


def _just_after(requested: Any) -> Any:
    """The next moment after a pointer's `requested_at`; a value CI did not write is returned."""
    try:
        moment = datetime.strptime(str(requested), _REQUESTED)
    except ValueError:
        return requested
    return (moment + timedelta(microseconds=1)).strftime(_REQUESTED)


def restore_pointer(
    store: Bucket, host: str, previous: dict[str, Any] | None, *, new_server: bool, force: bool
) -> None:
    """Point `host` back at the commit a ship replaced, so the pointer names the last good
    release.

    The pointer gets a new request, because the watcher records a request as handled only once
    its status is written: after a lost status it still holds the replaced pointer as handled.
    With a new one it ships nothing when it runs that commit and ships it back otherwise. A
    server that may be new gets a request just after the replaced one, which its watcher skips
    as meant for the server it replaced; one that already runs a release takes it. `force` is
    for a ship of the commit the pointer named: the host may run its new bundle under that name.
    """
    if previous is None:
        store.delete(pointer_key(host))
    elif new_server:
        requested = _just_after(previous.get("requested_at"))
        _put_pointer(store, host, {**previous, "requested_at": requested, "force": force})
    else:
        write_pointer(store, host, str(previous["commit"]), force=force)


def reported_line(status: dict[str, Any], known: set[str]) -> str:
    """The watcher's line, printable, without any value read in this run, at most 300
    characters: the VM's output is not trusted."""
    line = _UNPRINTABLE.sub(" ", str(status.get("line") or "")).strip()
    for value in sorted((v for v in known if v), key=len, reverse=True):
        line = line.replace(value, REDACTED)
    return line[:REPORTED_LIMIT]


def _left_pointing(host: str, commit: str, failure: Failure) -> str:
    return (
        f"the last good release of host {host} could not be put back ({failure.message}), so "
        f"{pointer_key(host)} may name {commit}, which was not found healthy"
    )


@dataclass(frozen=True)
class PullShip:
    """Ships to the hosts of one environment.

    `status_key` gives the key of a host's status for a commit, `no_answer` says why a watcher
    may not have answered within the window it is given, and `prepare` runs before a host's
    pointer moves.
    """

    store: Bucket
    outputs: EnvironmentOutputs
    status_key: Callable[[str, str], str]
    known_values: Callable[[], set[str]]
    no_answer: Callable[[int], str]
    prepare: Callable[[], None]
    sleep: Callable[[float], None]
    clock: Callable[[], float]
    poll: Callable[..., bool]

    def wait_status(
        self, host: str, commit: str, requested: str, window: int
    ) -> dict[str, Any] | None:
        """The status the watcher wrote for the pointer `requested`; None after `window` s.

        A read that fails is repeated within the window, because the host ships on regardless.
        """
        deadline = self.clock() + window
        while True:
            doc, unread = None, None
            try:
                doc = read_json(self.store, self.status_key(host, commit))
            except Failure as failure:
                unread = failure
            if (
                isinstance(doc, dict)
                and doc.get("requested_at") == requested
                and isinstance(doc.get("ok"), bool)
            ):
                return doc
            if self.clock() >= deadline:
                if unread is not None:
                    raise unread
                return None
            self.sleep(STATUS_POLL_SECONDS)

    def ship_host(
        self, host: str, bundle: Path, commit: str, *, first: bool, new_server: bool
    ) -> list[str]:
        """Upload `bundle`, point `host` at it, wait for its watcher, poll its components and
        point it back at the previous commit when a poll fails; the orphaned service volumes
        the watcher reported.

        A failed agent run is not rolled back from here: the agent restores the previous release
        itself when it fails after its swap, and its line says so. The pointer moves back to the
        last good release, and CI waits for the host to ship it only when it does not run it.
        A ship that times out, or a first ship whose poll fails, leaves the pointer as it found it,
        and so does one that an error or an interrupt ends before the release proved healthy.

        `first` gives the host the first-ship window whatever its pointer says, and `new_server`
        says its watcher skips the pointer of a server it replaced.
        """
        store = self.store
        target = self.outputs.hosts[host]
        previous = read_pointer(store, host)
        key = bundle_key(host, commit)
        # A commit's bundle also holds the outputs and authorities of its day, so shipping the
        # commit again replaces the bundle a rollback needs.
        replaced = None
        if previous is not None and previous["commit"] == commit:
            replaced = store.get(key)
            if replaced is None:
                previous = None
        window = SHIP_WINDOW if previous and not first else FIRST_SHIP_WINDOW
        # Without a pointer the host's release is unknown: a first ship whose poll failed left
        # `commit` running, and only `force` makes the watcher ship it again.
        force = previous is None or previous["commit"] == commit

        def undo(*, moved: bool) -> None:
            if replaced is not None:
                store.put(key, replaced)
            if moved:
                again = replaced is not None
                restore_pointer(store, host, previous, new_server=new_server, force=again)

        moved = False
        unhealthy = None
        try:
            store.put_file(key, bundle)
            self.prepare()
            moved = True
            requested = write_pointer(store, host, commit, force=force)
            status = self.wait_status(host, commit, requested, window)
            if status is None:
                raise self._timed_out(host, commit, previous, window)
            if status["ok"]:
                unhealthy = self._unhealthy(target.components, window)
        except BaseException as exc:
            try:
                undo(moved=moved)
            except Failure as failure:
                raise Failure(
                    ExitCode.TOOL_FAILED,
                    f"shipping to host {host} ended early "
                    f"({exc.message if isinstance(exc, Failure) else type(exc).__name__}); "
                    f"{_left_pointing(host, commit, failure)}",
                    details={"host": host, "commit": commit},
                ) from exc
            raise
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
            try:
                if previous is None:
                    store.delete(pointer_key(host))
                elif replaced is None and status.get("running") == previous["commit"]:
                    write_pointer(store, host, str(previous["commit"]), force=False)
                else:
                    # The agent went back to the release it ran last, which may never have been
                    # healthy, so this pointer makes the watcher ship the one that was.
                    rolled_back, outcome = self._point_back(host, str(previous["commit"]), replaced)
                    message += f"; {outcome}"
            except Failure as failure:
                message += f"; {_left_pointing(host, commit, failure)}"
            raise Failure(
                ExitCode.TOOL_FAILED,
                message + shipping.container_log_message(log),
                details={"host": host, "rolled_back": rolled_back, "container_log": log},
            )
        if unhealthy is not None:
            name, url = unhealthy
            message = f"{name} did not answer healthy at {url} within {window} s; "
            rolled_back = False
            try:
                if previous is None:
                    store.delete(pointer_key(host))
                    message += f"host {host} has no earlier release to roll back to"
                else:
                    back = str(previous["commit"])
                    rolled_back, outcome = self._point_back(host, back, replaced)
                    message += outcome
            except Failure as failure:
                message += _left_pointing(host, commit, failure)
            raise Failure(
                ExitCode.TOOL_FAILED,
                message,
                details={"component": name, "host": host, "url": url, "rolled_back": rolled_back},
            )

        volumes = status.get("volumes")
        return shipping.volume_names(volumes) if isinstance(volumes, list) else []

    def _timed_out(
        self, host: str, commit: str, previous: dict[str, Any] | None, window: int
    ) -> Failure:
        if previous is None:
            pointer = "the pointer is removed"
        else:
            pointer = (
                f"the pointer is back on {previous['commit']}, which a watcher still shipping "
                f"{commit} ships after it"
            )
        return Failure(
            ExitCode.TOOL_FAILED,
            f"host {host}: the watcher did not pick up bundle {commit} within {window} s; "
            f"{self.no_answer(window)}; {pointer}",
            details={"host": host, "commit": commit},
        )

    def _unhealthy(self, components: list[str], window: int) -> tuple[str, str] | None:
        """The first component that does not answer healthy, and its URL."""
        for name in components:
            url = component_url(self.outputs, name)
            if not self.poll(url, window, healthy=HEALTH[name].healthy):
                return name, url
        return None

    def _point_back(self, host: str, back: str, replaced: bytes | None = None) -> tuple[bool, str]:
        """Point `host` at `back`, wait for its watcher, and say whether it is back on it.

        `replaced` is the bundle this ship replaced under the same commit: it goes back first,
        and the host ships it although it runs that commit.
        A rollback that fails leaves the pointer on `back`: no release is known to work there.
        """
        if replaced is not None:
            self.store.put(bundle_key(host, back), replaced)
        requested = write_pointer(self.store, host, back, force=replaced is not None)
        try:
            undone = self.wait_status(host, back, requested, SHIP_WINDOW)
        except Failure as failure:
            return False, f"whether host {host} is back on {back} is unknown: {failure.message}"
        if undone is None:
            return False, (
                f"the watcher on host {host} did not pick up the rollback to {back} "
                f"within {SHIP_WINDOW} s"
            )
        if undone["ok"]:
            return True, f"host {host} is back on {back}"
        line = reported_line(undone, self.known_values())
        return False, f"the rollback on host {host} failed too: {line}"
