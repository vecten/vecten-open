"""Cloud SQL instances as the control plane reaches them beside Terraform: their addresses, the
administrator's password, final backups and the certificate authorities clients check them with.
"""

from __future__ import annotations

import re
import tempfile
import urllib.request
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from vecten.deploy.gcp.api import SQL, Api, GoogleError
from vecten.deploy.names import rds_identifier, snapshot_name
from vecten_shared import tls
from vecten_shared.output import ExitCode, Failure

POLL_SECONDS = 5.0
# One change at a time runs on an instance; an apply can end while Google still finishes one.
BUSY_LIMIT_SECONDS = 900.0
CHANGE_LIMIT_SECONDS = 900.0
# The first backup of a large instance copies every block.
BACKUP_LIMIT_SECONDS = 7200.0
SUCCESSFUL = "SUCCESSFUL"
CA_BUNDLES = "https://storage.googleapis.com/cloudsql-ca-bundles"
_CERTIFICATE = re.compile(rb"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----")


def _project_url(api: Api) -> str:
    return f"{SQL}/projects/{api.project}"


def instance_url(api: Api, name: str) -> str:
    return f"{_project_url(api)}/instances/{name}"


def find_instance(api: Api, name: str) -> dict[str, Any] | None:
    return api.get(instance_url(api, name))


def has_public_address(instance: dict[str, Any]) -> bool | None:
    """None when Google does not say, which proves nothing either way."""
    settings = instance.get("settings") or {}
    found = (settings.get("ipConfiguration") or {}).get("ipv4Enabled")
    return found if isinstance(found, bool) else None


def public_address(instance: dict[str, Any]) -> str | None:
    """The address clients connect to; `OUTGOING` ones only leave the instance."""
    for entry in instance.get("ipAddresses") or []:
        if entry.get("type") == "PRIMARY":
            return entry.get("ipAddress")
    return None


def _run(api: Api, limit: float, start: Callable[[], dict]) -> None:
    """Start a change once the instance is free, and wait for it to end."""
    began = api.clock()
    while True:
        try:
            operation = start()
            break
        except GoogleError as error:
            if error.status != 409 or api.clock() - began > BUSY_LIMIT_SECONDS:
                raise
        api.sleep(POLL_SECONDS)
    began = api.clock()
    while operation.get("status") != "DONE":
        if api.clock() - began > limit:
            raise Failure(
                ExitCode.TOOL_FAILED, f"Google Cloud sqladmin did not finish within {int(limit)} s"
            )
        api.sleep(POLL_SECONDS)
        operation = api.request("GET", f"{_project_url(api)}/operations/{operation['name']}")
    if operation.get("error"):
        codes = [str(e.get("code")) for e in operation["error"].get("errors") or []]
        named = ", ".join(c for c in codes if re.fullmatch(r"[A-Za-z_]{1,64}", c)) or "an error"
        raise Failure(ExitCode.TOOL_FAILED, f"Google Cloud sqladmin ended with {named}")


def set_password(api: Api, name: str, user: str, password: str) -> None:
    url = f"{instance_url(api, name)}/users"
    body = {"name": user, "password": password}
    _run(api, CHANGE_LIMIT_SECONDS, lambda: api.request("PUT", url, body, {"name": user}))


def final_backups(
    api: Api,
    project: str,
    env: str,
    keys: Iterable[str],
    now: datetime,
    *,
    on_created: Callable[[str], None],
    absent: list[str],
) -> list[str]:
    """Back up every instance and return the backups' names, each once it succeeded.

    They are backups of the project, which outlive the instance. An instance that no longer
    exists holds no data, so its name goes to `absent`. All are looked up before the first
    backup, so a refusal leaves none behind.
    """
    found = {key: find_instance(api, rds_identifier(project, env, key)) for key in sorted(keys)}
    for key, instance in found.items():
        name = rds_identifier(project, env, key)
        if instance is None:
            absent.append(name)
        elif not (instance.get("settings") or {}).get("retainBackupsOnDelete"):
            raise _not_backed_up(
                name,
                "it is not set to keep its backups when it is deleted; run "
                f"`vecten deploy --env {env}`, which sets that",
            )
    kept: list[str] = []
    for key, instance in found.items():
        if instance is None:
            continue
        name = rds_identifier(project, env, key)
        label = snapshot_name(project, env, key, now)
        try:
            backup = _back_up(api, name, label)
        except Failure as failure:
            raise _not_backed_up(name, failure.message) from None
        kept.append(backup)
        on_created(backup)
    return kept


def _back_up(api: Api, instance: str, label: str) -> str:
    url = f"{_project_url(api)}/backups"
    body = {"instance": instance, "description": label}
    _run(api, BACKUP_LIMIT_SECONDS, lambda: api.request("POST", url, body))
    made = [b for b in api.listed(url, "backups") if b.get("description") == label]
    states = [str(b.get("state")) for b in made]
    if states != [SUCCESSFUL]:
        raise Failure(
            ExitCode.TOOL_FAILED, f"its backup {label} is {', '.join(states) or 'not listed'}"
        )
    return str(made[0]["name"])


def _not_backed_up(instance: str, reason: str) -> Failure:
    return Failure(
        ExitCode.REFUSED,
        f"the final backup of {instance} was not made: {reason}. Nothing was destroyed",
        details={"instance": instance},
    )


def fetch_ca_bundle(region: str) -> bytes:
    """The authorities Google signs the region's databases with, as it publishes them now."""
    url = f"{CA_BUNDLES}/{region}.pem"
    try:
        with urllib.request.urlopen(url, timeout=30, context=tls.context()) as response:
            data = response.read(1_000_000)
    except OSError as exc:
        hint = f"; {tls.CERTIFICATE_HINT}" if tls.certificate_failure(exc) else ""
        raise Failure(
            ExitCode.TOOL_FAILED, f"downloading {url} failed: {type(exc).__name__}{hint}"
        ) from None
    if not _CERTIFICATE.search(data):
        raise Failure(ExitCode.TOOL_FAILED, f"{url} holds no certificates")
    return data


@contextmanager
def ca_file(region: str) -> Generator[Path]:
    data = fetch_ca_bundle(region)
    with tempfile.NamedTemporaryFile(prefix="vecten-cloudsql-ca-", suffix=".pem") as file:
        file.write(data)
        file.flush()
        yield Path(file.name)
