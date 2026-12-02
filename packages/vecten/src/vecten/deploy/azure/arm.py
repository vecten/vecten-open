"""Azure Resource Manager over azure-core's pipeline, without the per-service SDKs.

Requests are signed with `vecten_shared.azure_clients.credential()`: the human's `az` login on the
laptop, the workflow's federated identity in CI. A `PUT` or `PATCH` that Azure finishes later
answers 201 or 202 with an operation to poll; `put` and `patch` wait for it and return the resource
as it then stands. An error names the method, the resource type, the HTTP status and Azure's error
code, never Azure's message, which can quote the request.
"""

from __future__ import annotations

import builtins
import re
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urljoin

from vecten_shared import azure_clients
from vecten_shared.output import ExitCode, Failure

MANAGEMENT = "https://management.azure.com"
SCOPE = f"{MANAGEMENT}/.default"
POLL_SECONDS = 5.0
POLL_TIMEOUT_SECONDS = 1800.0
TERMINAL = {"succeeded", "failed", "canceled", "cancelled"}
_PLAIN_CODE = re.compile(r"[A-Za-z0-9._-]{1,64}")


class ArmError(Failure):
    """An answer with an error status, or a long operation that ended other than Succeeded."""

    def __init__(self, method: str, what: str, status: int, error: str | None):
        reason = f"HTTP {status}" + (f" {error}" if error else "")
        super().__init__(ExitCode.TOOL_FAILED, f"Azure {method} {what} failed: {reason}")
        self.status = status
        self.error = error


def resource_type(path: str) -> str:
    """The resource type a path names, as `Microsoft.Storage/storageAccounts`, for messages."""
    parts = [p for p in path.split("/") if p]
    lowered = [p.lower() for p in parts]
    if "providers" in lowered:
        start = len(lowered) - 1 - lowered[::-1].index("providers")
        rest = parts[start + 1 :]
        # Namespace, then type and name pairs; a trailing type names a collection.
        return "/".join([rest[0], *rest[1::2]]) if rest else "providers"
    if "resourcegroups" in lowered:
        return "resourceGroups"
    return parts[0] if parts else "/"


def _error_code(doc: Any) -> str | None:
    if isinstance(doc, dict):
        error = doc.get("error", doc)
        code = error.get("code") if isinstance(error, dict) else None
        if isinstance(code, str) and _PLAIN_CODE.fullmatch(code):
            return code
    return None


class Arm:
    def __init__(
        self,
        *,
        sleep: Callable[[float], None] = time.sleep,
        poll_seconds: float = POLL_SECONDS,
        timeout: float = POLL_TIMEOUT_SECONDS,
    ):
        from azure.core import PipelineClient
        from azure.core.pipeline.policies import (
            BearerTokenCredentialPolicy,
            HeadersPolicy,
            RetryPolicy,
            UserAgentPolicy,
        )

        self._client = PipelineClient(
            MANAGEMENT,
            policies=[
                HeadersPolicy(),
                UserAgentPolicy(sdk_moniker="vecten"),
                RetryPolicy(),
                BearerTokenCredentialPolicy(azure_clients.credential(), SCOPE),
            ],
            **azure_clients.client_options(),
        )
        self._sleep = sleep
        self._poll_seconds = poll_seconds
        self._timeout = timeout

    def _send(self, method: str, url: str, api_version: str | None, body: Any = None) -> Any:
        from azure.core.exceptions import AzureError
        from azure.core.rest import HttpRequest

        params = {"api-version": api_version} if api_version else None
        request = HttpRequest(method, url, params=params, json=body)
        try:
            return self._client.send_request(request)
        except AzureError as exc:
            raise Failure(
                ExitCode.TOOL_FAILED,
                f"Azure {method} {resource_type(url)} failed: {azure_clients.azure_reason(exc)}",
            ) from None

    @staticmethod
    def _json(response: Any) -> Any:
        try:
            return response.json() if response.content else None
        except ValueError:
            return None

    def _check(self, method: str, path: str, response: Any) -> Any:
        if response.status_code >= 400:
            raise ArmError(
                method, resource_type(path), response.status_code, _error_code(self._json(response))
            )
        return self._json(response)

    def get(self, path: str, api_version: str) -> dict | None:
        response = self._send("GET", MANAGEMENT + path, api_version)
        if response.status_code == 404:
            return None
        return self._check("GET", path, response)

    def list(self, path: str, api_version: str) -> builtins.list[dict]:
        found: list[dict] = []
        url: str | None = MANAGEMENT + path
        version: str | None = api_version
        while url:
            doc = self._check("GET", path, self._send("GET", url, version)) or {}
            found.extend(doc.get("value", []))
            # nextLink carries its own query, the api-version among it.
            url, version = doc.get("nextLink"), None
        return found

    def post(self, path: str, api_version: str, body: Any = None) -> Any:
        return self._check("POST", path, self._send("POST", MANAGEMENT + path, api_version, body))

    def delete(self, path: str, api_version: str) -> None:
        """Delete, waiting while Azure answers 202 and finishes it later."""
        response = self._send("DELETE", MANAGEMENT + path, api_version)
        if response.status_code == 404:
            return
        self._check("DELETE", path, response)
        operation = response.headers.get("Azure-AsyncOperation")
        location = response.headers.get("Location")
        if response.status_code == 202 and (operation or location):
            self._wait(
                "DELETE",
                path,
                operation and urljoin(MANAGEMENT, operation),
                location and urljoin(MANAGEMENT, location),
                response,
            )

    def put(self, path: str, api_version: str, body: Any) -> dict:
        return self._write("PUT", path, api_version, body)

    def patch(self, path: str, api_version: str, body: Any) -> dict:
        return self._write("PATCH", path, api_version, body)

    def _write(self, method: str, path: str, api_version: str, body: Any) -> dict:
        response = self._send(method, MANAGEMENT + path, api_version, body)
        doc = self._check(method, path, response)
        operation = response.headers.get("Azure-AsyncOperation")
        location = response.headers.get("Location")
        finished = response.status_code != 202 and self._state(doc) in TERMINAL
        if finished:
            # A 200 or 201 whose body is final is done, whatever headers come with it:
            # Managed Identity answers a create with a Location naming the resource itself.
            if self._state(doc) != "succeeded":
                raise ArmError(
                    method, resource_type(path), response.status_code, self._state(doc).title()
                )
            return doc or {}
        if operation or (response.status_code == 202 and location):
            self._wait(
                method,
                path,
                operation and urljoin(MANAGEMENT, operation),
                location and urljoin(MANAGEMENT, location),
                response,
            )
        else:
            self._wait_resource(method, path, api_version, response)
        return self.get(path, api_version) or {}

    @staticmethod
    def _state(doc: Any) -> str:
        if isinstance(doc, dict):
            state = (doc.get("properties") or {}).get("provisioningState")
            if isinstance(state, str):
                return state.lower()
        return "succeeded"

    def _pause(self, method: str, response: Any, started: float, path: str) -> None:
        if time.monotonic() - started > self._timeout:
            raise Failure(
                ExitCode.TOOL_FAILED,
                f"Azure {method} {resource_type(path)} did not finish within "
                f"{int(self._timeout)} s",
            )
        try:
            delay = float(response.headers.get("Retry-After", self._poll_seconds))
        except ValueError:
            delay = self._poll_seconds
        self._sleep(delay)

    def _wait(
        self, method: str, path: str, operation: str | None, location: str | None, response: Any
    ) -> None:
        started = time.monotonic()
        while True:
            self._pause(method, response, started, path)
            if operation:
                response = self._send("GET", operation, None)
                doc = self._check(method, path, response) or {}
                status = str(doc.get("status", "")).lower()
                if status == "succeeded":
                    return
                if status in TERMINAL:
                    code = _error_code(doc)
                    raise ArmError(method, resource_type(path), response.status_code, code)
            else:
                assert location is not None
                response = self._send("GET", location, None)
                self._check(method, path, response)
                if response.status_code != 202:
                    return

    def _wait_resource(self, method: str, path: str, api_version: str, response: Any) -> None:
        started = time.monotonic()
        while True:
            self._pause(method, response, started, path)
            response = self._send("GET", MANAGEMENT + path, api_version)
            doc = self._check(method, path, response)
            state = self._state(doc)
            if state == "succeeded":
                return
            if state in TERMINAL:
                raise ArmError(method, resource_type(path), response.status_code, state.title())
