"""Google Cloud at run time: secrets from Secret Manager, the rest from the outputs file.

Code on the VMs gets this class; it signs with application default credentials (see
`vecten_shared.google_clients`). A name `NAME` of scope `s` is the secret
`vecten-<project>-<env>-<s>-<NAME>`, because a Google secret name holds no `/`, in the Google
Cloud project of the environment:

- `[environments.<env>] cloud_ids["project"]` in vecten.toml, which `bootstrap` writes;
- where that is absent, `GOOGLE_CLOUD_PROJECT`. vecten.toml wins because a person's shell often
  sets the variable to another project.
"""

from __future__ import annotations

import base64
import binascii
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from vecten_shared import google_clients
from vecten_shared.names import check_secret_name, secret_name_problem
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import SCOPES, LogTarget, SecretNotSet, scope_for
from vecten_shared.provider.runtime import RUNTIME_WRITABLE, OutputsRuntimeProvider

__all__ = [
    "RUNTIME_WRITABLE",
    "GcpRuntimeProvider",
    "SecretManagerError",
    "gcp_secret_name",
    "gcp_secret_prefix",
]

API_ROOT = "https://secretmanager.googleapis.com/v1"
PROJECT_ID_VAR = "GOOGLE_CLOUD_PROJECT"
PAGE_SIZE = 250
HTTP_TIMEOUT_SECONDS = 30
MAX_SECRET_ID = 255
# Google serves a new version at once by its number only; `latest` can lag by minutes. One
# answer naming it proves one replica, so a write waits for several in a row.
VISIBLE_READS = 3
VISIBLE_INTERVAL_SECONDS = 1
VISIBLE_TIMEOUT_SECONDS = 60


def gcp_secret_prefix(project: str, env: str) -> str:
    return f"vecten-{project}-{env}-"


def gcp_secret_name(project: str, env: str, name: str) -> str:
    check_secret_name(name)
    stored = f"{gcp_secret_prefix(project, env)}{scope_for(name)}-{name}"
    if len(stored) > MAX_SECRET_ID:
        raise Failure(
            ExitCode.USAGE,
            f"secret {name} would be stored on Google Cloud under a name of {len(stored)} "
            f"characters; Secret Manager allows {MAX_SECRET_ID}",
        )
    return stored


class SecretManagerError(Exception):
    """An error status from Secret Manager, which `_call` raises and the callers map."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


def _version_number(name: object) -> int | None:
    """N in the resource name `projects/…/secrets/…/versions/N`."""
    number = name.rpartition("/versions/")[2] if isinstance(name, str) else ""
    return int(number) if number.isascii() and number.isdigit() else None


def _store_failure(operation: str, reason: str) -> Failure:
    return Failure(ExitCode.TOOL_FAILED, f"Secret Manager {operation} failed: {reason}")


class GcpRuntimeProvider(OutputsRuntimeProvider):
    def __init__(self, project_root: Path, env: str):
        super().__init__(project_root, env)
        # secret path -> the newest version this process wrote
        self._written: dict[str, int] = {}

    def _project_id(self) -> str:
        facts = self.config().environments.get(self.env)
        from_config = facts.cloud_ids.get("project") if facts else None
        project_id = from_config or os.environ.get(PROJECT_ID_VAR)
        if not project_id:
            raise Failure(
                ExitCode.CONFIG,
                f'vecten.toml: [environments.{self.env}] cloud_ids["project"] is not set and '
                f"{PROJECT_ID_VAR} is empty; run `vecten bootstrap --env {self.env}`",
            )
        return project_id

    def _session(self) -> Any:
        return google_clients.session()

    def _secret_path(self, name: str) -> str:
        return f"secrets/{gcp_secret_name(self.config().project.name, self.env, name)}"

    def _call(
        self,
        operation: str,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """One request under the environment's project.

        A sign-in or network failure names its exception type only, because its text can carry
        the request.
        """
        from google.auth.exceptions import GoogleAuthError
        from requests import RequestException

        url = f"{API_ROOT}/projects/{quote(self._project_id(), safe='')}/{path}"
        try:
            with self._session() as session:
                response = session.request(
                    method, url, params=params, json=payload, timeout=HTTP_TIMEOUT_SECONDS
                )
        except (GoogleAuthError, RequestException) as exc:
            raise _store_failure(operation, type(exc).__name__) from None
        try:
            doc = response.json()
        except ValueError:
            doc = None
        if response.status_code >= 400:
            raise SecretManagerError(
                response.status_code, google_clients.google_reason(response.status_code, doc)
            )
        if not isinstance(doc, dict):
            raise _store_failure(operation, f"HTTP {response.status_code} with no JSON object")
        return doc

    def _access(self, path: str, version: int | str) -> dict[str, Any]:
        return self._call("AccessSecretVersion", "GET", f"{path}/versions/{version}:access")

    def _newest(self, path: str) -> dict[str, Any]:
        """The newest version, never one older than this process wrote."""
        try:
            doc = self._access(path, "latest")
        except SecretManagerError as error:
            if error.status != 404 or path not in self._written:
                raise
        else:
            if (_version_number(doc.get("name")) or 0) >= self._written.get(path, 0):
                return doc
        return self._access(path, self._written[path])

    def _wait_until_visible(self, name: str, path: str) -> None:
        """Return once `latest` gives the version just written, as another process reads it.

        A newer version is another writer's and holds nothing of this one, so it fails the
        write: a caller that went on would set a credential no reader can find.
        """
        written = self._written[path]
        deadline = time.monotonic() + VISIBLE_TIMEOUT_SECONDS
        seen = 0
        while True:
            try:
                served = _version_number(self._access(path, "latest").get("name")) or 0
            except SecretManagerError as error:
                if error.status != 404:
                    raise _store_failure("AccessSecretVersion", error.reason) from None
                served = 0
            if served > written:
                raise Failure(
                    ExitCode.TOOL_FAILED,
                    f"secret {name} was stored in {self.env}, but another process replaced it "
                    "with a newer version at the same time",
                )
            seen = seen + 1 if served == written else 0
            if seen == VISIBLE_READS:
                return
            if time.monotonic() >= deadline:
                raise Failure(
                    ExitCode.TOOL_FAILED,
                    f"secret {name} was stored in {self.env}, but Secret Manager does not serve "
                    f"the new version as the latest after {VISIBLE_TIMEOUT_SECONDS} seconds",
                )
            time.sleep(VISIBLE_INTERVAL_SECONDS)

    def get_secret(self, name: str) -> str:
        path = self._secret_path(name)
        set_hint = f"run `vecten secret set {name} --env {self.env}`"
        try:
            doc = self._newest(path)
        except SecretManagerError as error:
            # A secret Terraform created with no version yet answers not found as well.
            if error.status == 404:
                raise SecretNotSet(f"secret {name} is not set in {self.env}; {set_hint}") from None
            raise _store_failure("AccessSecretVersion", error.reason) from None
        payload = doc.get("payload")
        data = payload.get("data") if isinstance(payload, dict) else None
        try:
            value = base64.b64decode(data or "", validate=True).decode("utf-8")
        except binascii.Error, ValueError, TypeError:
            value = ""
        if not value:
            raise Failure(
                ExitCode.PREREQUISITE,
                f"secret {name} in {self.env} holds no text value; {set_hint}",
            )
        return value

    def put_secret(self, name: str, value: str) -> None:
        """Store a new version and wait until readers get it.

        A caller changes the credential itself next, so a restart that still read the old
        version would be locked out.
        """
        path = self._secret_path(name)
        if not self.may_write(name):
            raise self._write_refused(name)
        payload = {"payload": {"data": base64.b64encode(value.encode("utf-8")).decode("ascii")}}
        try:
            doc = self._call("AddSecretVersion", "POST", f"{path}:addVersion", payload=payload)
        except SecretManagerError as error:
            # Terraform creates every secret a VM writes; its account may only add versions.
            if error.status == 404:
                raise Failure(
                    ExitCode.PREREQUISITE,
                    f"secret {name} does not exist in {self.env}; "
                    f"run `vecten deploy --env {self.env}` to create it",
                ) from None
            raise _store_failure("AddSecretVersion", error.reason) from None
        version = _version_number(doc.get("name"))
        if version is None:
            raise _store_failure("AddSecretVersion", "the answer names no version")
        self._written[path] = version
        self._wait_until_visible(name, path)

    def _has_value(self, path: str) -> bool:
        try:
            version = self._call("GetSecretVersion", "GET", f"{path}/versions/latest")
        except SecretManagerError as error:
            if error.status == 404:
                return False
            raise _store_failure("GetSecretVersion", error.reason) from None
        return version.get("state") == "ENABLED"

    def list_secrets(self) -> list[str]:
        """The names that hold a value. Google grants listing on the whole project only, so a
        VM's account, which holds its own scopes, is refused here."""
        prefix = gcp_secret_prefix(self.config().project.name, self.env)
        names: set[str] = set()
        token: str | None = None
        while True:
            params = {"pageSize": PAGE_SIZE, **({"pageToken": token} if token else {})}
            try:
                doc = self._call("ListSecrets", "GET", "secrets", params=params)
            except SecretManagerError as error:
                raise _store_failure("ListSecrets", error.reason) from None
            for entry in doc.get("secrets") or []:
                stored = str(entry.get("name", "")).rpartition("/")[2]
                if not stored.startswith(prefix):
                    continue
                scope, _, name = stored[len(prefix) :].partition("-")
                # get_secret takes a valid name under its own scope only, so the listing does
                # too; `prod-platform`'s secrets also start with `prod`'s prefix and a scope.
                if scope not in SCOPES or secret_name_problem(name) or scope_for(name) != scope:
                    continue
                if self._has_value(f"secrets/{stored}"):
                    names.add(name)
            token = doc.get("nextPageToken")
            if not token:
                return sorted(names)

    def log_target(self, env: str) -> LogTarget:
        self._check_env(env)
        return LogTarget(kind="bucket", location=f"{self.outputs().bucket}/platform/logs")
