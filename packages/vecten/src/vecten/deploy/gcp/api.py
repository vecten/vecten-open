"""Google Cloud's REST APIs, without the per-service client libraries.

Requests are signed with `vecten_shared.google_clients`: the operator's application default
credentials on the laptop, the workflow's federated identity in CI. An error names the method, the
service, the HTTP status and Google's error status, never Google's message, which can quote the
request.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from vecten_shared import google_clients
from vecten_shared.output import ExitCode, Failure

RESOURCES = "https://cloudresourcemanager.googleapis.com/v3"
SERVICES = "https://serviceusage.googleapis.com/v1"
IAM = "https://iam.googleapis.com/v1"
IAM_CREDENTIALS = "https://iamcredentials.googleapis.com/v1"
STORAGE = "https://storage.googleapis.com/storage/v1"
SQL = "https://sqladmin.googleapis.com/v1"
DNS = "https://dns.googleapis.com/dns/v1"
HTTP_TIMEOUT_SECONDS = 60
POLL_SECONDS = 2.0
OPERATION_TIMEOUT_SECONDS = 600.0
# How long Google may refuse calls to an API after its enabling has finished.
ENABLED_LAG_SECONDS = 180.0
READ_TRIES = 4
TRANSIENT = (500, 502, 503, 504)
# Quotas are counted by the minute; a project may make five service accounts in one.
QUOTA_POLL_SECONDS = 10.0
QUOTA_LIMIT_SECONDS = 180.0


class GoogleError(Failure):
    """An answer with an error status, or a long operation that ended in an error."""

    def __init__(self, method: str, service: str, status: int, body: object):
        reason = google_clients.google_reason(status, body)
        super().__init__(ExitCode.TOOL_FAILED, f"Google Cloud {method} {service} failed: {reason}")
        self.status = status
        self.disabled_api = "SERVICE_DISABLED" in _detail_reasons(body)


def _detail_reasons(body: object) -> set[str]:
    error = body.get("error") if isinstance(body, dict) else None
    details = error.get("details") if isinstance(error, dict) else None
    if not isinstance(details, list):
        return set()
    return {str(d.get("reason")) for d in details if isinstance(d, dict)}


class Api:
    """Calls on behalf of one project, which also carries their quota.

    With `token` the calls are signed with that access token instead of the login's. The project
    is named as the one to count calls against for an operator only: a workflow's account
    counts against its own project, this one, and may not name any.
    """

    def __init__(
        self,
        project: str,
        *,
        token: str | None = None,
        operator: bool = True,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.project = project
        self.sleep = sleep
        self.clock = clock
        self._headers = {"x-goog-user-project": project} if operator and not token else {}
        self._session = google_clients.session(token=token, quota_project=project)
        self._enabled_at: float | None = None

    def acting_with(self, token: str) -> Api:
        return Api(self.project, token=token, sleep=self.sleep, clock=self.clock)

    def _send(self, method: str, url: str, body: Any, params: Any) -> tuple[int, Any]:
        from google.auth.exceptions import GoogleAuthError
        from requests import RequestException

        try:
            response = self._session.request(
                method,
                url,
                json=body,
                params=params,
                headers=self._headers,
                timeout=HTTP_TIMEOUT_SECONDS,
            )
        except (GoogleAuthError, RequestException) as exc:
            raise Failure(
                ExitCode.TOOL_FAILED,
                f"Google Cloud {method} {_service(url)} failed: {type(exc).__name__}",
            ) from None
        try:
            return response.status_code, response.json() if response.content else {}
        except ValueError:
            return response.status_code, None

    def request(self, method: str, url: str, body: Any = None, params: Any = None) -> dict:
        tries = 0
        started = self.clock()
        while True:
            status, doc = self._send(method, url, body, params)
            if status < 400:
                if not isinstance(doc, dict):
                    raise Failure(
                        ExitCode.TOOL_FAILED,
                        f"Google Cloud {method} {_service(url)} answered with something that is "
                        "not a JSON object; run the command again",
                    )
                return doc
            error = GoogleError(method, _service(url), status, doc)
            tries += 1
            if self._just_enabled() and error.disabled_api:
                self.sleep(5)
            # Google did nothing for a call over quota, so a write is as safe to repeat as a read.
            elif status == 429 and self.clock() - started < QUOTA_LIMIT_SECONDS:
                self.sleep(QUOTA_POLL_SECONDS)
            elif method == "GET" and status in TRANSIENT and tries < READ_TRIES:
                self.sleep(tries)
            else:
                raise error

    def _just_enabled(self) -> bool:
        return (
            self._enabled_at is not None and self.clock() - self._enabled_at < ENABLED_LAG_SECONDS
        )

    def get(self, url: str, params: Any = None) -> dict | None:
        """The resource, None where Google says it does not exist."""
        try:
            return self.request("GET", url, params=params)
        except GoogleError as error:
            if error.status == 404:
                return None
            raise

    def listed(self, url: str, key: str, params: dict[str, Any] | None = None) -> list[dict]:
        found: list[dict] = []
        token: str | None = None
        while True:
            doc = self.request(
                "GET", url, params={**(params or {}), **({"pageToken": token} if token else {})}
            )
            found.extend(doc.get(key) or [])
            token = doc.get("nextPageToken")
            if not token:
                return found

    def finish(self, base: str, operation: dict) -> dict:
        """Wait for a long operation; an answer that names none is already the result."""
        started = self.clock()
        while "/operations/" in f"/{operation.get('name', '')}" and not operation.get("done"):
            if self.clock() - started > OPERATION_TIMEOUT_SECONDS:
                raise Failure(
                    ExitCode.TOOL_FAILED,
                    f"Google Cloud {_service(base)} did not finish within "
                    f"{int(OPERATION_TIMEOUT_SECONDS)} s",
                )
            self.sleep(POLL_SECONDS)
            operation = self.request("GET", f"{base}/{operation['name']}")
        error = operation.get("error")
        if error:
            raise GoogleError("operation", _service(base), int(error.get("code") or 0), operation)
        return operation

    def enable(self, services: tuple[str, ...]) -> list[str]:
        """Enable the APIs of the project that are off; the ones this call turned on."""
        project = f"projects/{self.project}"
        names = [f"{project}/services/{s}.googleapis.com" for s in services]
        doc = self.request(
            "GET", f"{SERVICES}/{project}/services:batchGet", params={"names": names}
        )
        states = {
            str(s.get("name", "")).rpartition("/")[2]: s.get("state")
            for s in doc.get("services") or []
        }
        off = [s for s in services if states.get(f"{s}.googleapis.com") != "ENABLED"]
        if off:
            body = {"serviceIds": [f"{s}.googleapis.com" for s in off]}
            url = f"{SERVICES}/{project}/services:batchEnable"
            self.finish(SERVICES, self.request("POST", url, body))
            self._enabled_at = self.clock()
        return off


def _service(url: str) -> str:
    return (urlsplit(url).hostname or "").partition(".")[0]
