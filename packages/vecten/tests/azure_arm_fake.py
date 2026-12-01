"""Azure Resource Manager in process, behind the real azure-core pipeline.

`FakeArm` is a `requests` adapter mounted on a real `RequestsTransport`, so requests are signed
and retried by the pipeline the CLI uses before they reach it. It keeps resources by their
lower-cased ID, answers `PUT` with the stored resource and `provisioningState: Succeeded`, and
lists a collection by the resources stored directly under it.
"""

from __future__ import annotations

import copy
import io
import json
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from requests.adapters import BaseAdapter
from requests.structures import CaseInsensitiveDict

TOKEN = "fake-arm-token"
HOST = "management.azure.com"


@dataclass
class FakeCredential:
    scopes: list[str] = field(default_factory=list)
    claims: dict = field(default_factory=lambda: {"oid": "operator-oid", "idtyp": "user"})

    def get_token(self, *scopes, **kwargs):
        import base64

        from azure.core.credentials import AccessToken

        self.scopes.extend(scopes)
        payload = base64.urlsafe_b64encode(json.dumps(self.claims).encode()).decode().rstrip("=")
        return AccessToken(f"e30.{payload}.sig", 2**31 - 1)


def _response(request, status: int, doc: dict | None = None, headers: dict | None = None):
    body = b"" if doc is None else json.dumps(doc).encode()
    response = requests.Response()
    response.status_code = status
    response.headers = CaseInsensitiveDict(headers or {})
    response.headers.setdefault("Content-Type", "application/json")
    response.headers.setdefault("Content-Length", str(len(body)))
    response._content = body
    response._content_consumed = True
    response.raw = io.BytesIO(body)
    response.request = request
    response.url = request.url
    response.reason = "fake"
    return response


class FakeArm(BaseAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.resources: dict[str, dict] = {}
        self.calls: list[tuple[str, str, dict | None]] = []
        # (method, lower-cased path) -> (status, error code), answered instead of the resource
        self.fail: dict[tuple[str, str], tuple[int, str]] = {}
        # lower-cased path -> how many polls a PUT to it stays InProgress
        self.slow: dict[str, int] = {}
        self._operations: dict[str, dict] = {}
        self.page_size = 2
        # Called with (path, body) as a run command is created, to play the VM's part.
        self.on_run_command = None
        # Global names another tenant holds, which checkNameAvailability reports as taken.
        self.taken: set[str] = set()
        self.credential = FakeCredential()

    def install_with(self, monkeypatch: pytest.MonkeyPatch, data_plane: BaseAdapter) -> FakeArm:
        """Install beside a fake of Azure's data planes, which answers every other host."""
        from azure.core.pipeline.transport import RequestsTransport

        from vecten_shared import azure_clients

        session = requests.Session()
        session.mount("https://", data_plane)
        session.mount(f"https://{HOST}", self)
        transport = RequestsTransport(session=session, session_owner=False)
        monkeypatch.setattr(azure_clients, "TRANSPORT", transport)
        monkeypatch.setattr(azure_clients, "credential", lambda: self.credential)
        return self

    def install(self, monkeypatch: pytest.MonkeyPatch) -> FakeArm:
        from azure.core.pipeline.transport import RequestsTransport

        from vecten_shared import azure_clients

        session = requests.Session()
        session.mount("https://", self)
        transport = RequestsTransport(session=session, session_owner=False)
        monkeypatch.setattr(azure_clients, "TRANSPORT", transport)
        monkeypatch.setattr(azure_clients, "credential", lambda: self.credential)
        return self

    def add(self, resource_id: str, doc: dict | None = None) -> dict:
        stored = {"id": resource_id, "name": resource_id.rsplit("/", 1)[-1], **(doc or {})}
        self.resources[resource_id.lower()] = stored
        return stored

    def get(self, resource_id: str) -> dict | None:
        return self.resources.get(resource_id.lower())

    def writes(self, method: str = "PUT") -> list[str]:
        return [path for m, path, _ in self.calls if m == method]

    def close(self) -> None:
        pass

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        url = urlsplit(request.url)
        path = url.path.rstrip("/")
        key = path.lower()
        body = json.loads(request.body) if request.body else None
        if url.hostname != HOST:
            return _response(request, 404, {"error": {"code": "UnknownHost"}})
        self.calls.append((request.method, path, body))
        if not request.headers.get("Authorization", "").startswith("Bearer "):
            return _response(request, 401, {"error": {"code": "AuthenticationFailed"}})
        if (request.method, key) in self.fail:
            status, code = self.fail[(request.method, key)]
            return _response(request, status, {"error": {"code": code, "message": "fake"}})
        if key.startswith("/operations/"):
            return self._operation(request, key)
        if request.method == "GET":
            if key in self.resources:
                return _response(request, 200, self.resources[key])
            listed = self._listing(key)
            if listed is not None:
                return self._page(request, path, listed, url)
            return _response(request, 404, {"error": {"code": "ResourceNotFound"}})
        if request.method == "PUT":
            return self._put(request, path, key, body or {})
        if request.method == "POST":
            if key.endswith("/checknameavailability"):
                taken = (body or {}).get("name") in self.taken
                return _response(request, 200, {"nameAvailable": not taken})
            return _response(request, 200, {})
        if request.method == "PATCH":
            if key not in self.resources:
                return _response(request, 404, {"error": {"code": "ResourceNotFound"}})
            stored = self.resources[key]
            for field_name, value in (body or {}).items():
                if isinstance(value, dict):
                    stored.setdefault(field_name, {}).update(value)
                else:
                    stored[field_name] = value
            return _response(request, 200, stored)
        if request.method == "DELETE":
            self.resources.pop(key, None)
            return _response(request, 200)
        return _response(request, 405)

    def _put(self, request, path: str, key: str, body: dict):
        if "/runcommands/" in key and self.on_run_command is not None:
            self.on_run_command(path, body)
        existed = key in self.resources
        doc = copy.deepcopy(body)
        doc["id"] = path
        doc["name"] = path.rsplit("/", 1)[-1]
        doc.setdefault("properties", {})
        doc["properties"]["provisioningState"] = "Succeeded"
        if (
            key.split("/providers/")[-1].startswith(
                "microsoft.managedidentity/userassignedidentities/"
            )
            and key.count("/") == 8
        ):
            name = doc["name"]
            doc["properties"].update(
                {
                    "principalId": f"principal-{name}",
                    "clientId": f"client-{name}",
                    "tenantId": "tenant-1",
                }
            )
        self.resources[key] = doc
        polls = self.slow.get(key, 0)
        if polls:
            operation = f"/operations/{len(self._operations)}"
            self._operations[operation] = {"remaining": polls}
            headers = {"Azure-AsyncOperation": f"https://{HOST}{operation}", "Retry-After": "0"}
            creating = copy.deepcopy(doc)
            creating["properties"]["provisioningState"] = "Creating"
            return _response(request, 201, creating, headers)
        # Managed Identity answers a create with 201, the finished resource and a Location
        # header naming the resource.
        headers = {} if existed else {"Location": path}
        return _response(request, 200 if existed else 201, doc, headers)

    def _operation(self, request, key: str):
        state = self._operations[key]
        if state["remaining"] > 0:
            state["remaining"] -= 1
            return _response(request, 200, {"status": "InProgress"}, {"Retry-After": "0"})
        return _response(request, 200, {"status": "Succeeded"})

    def _listing(self, key: str) -> list[dict] | None:
        parts = key.split("/")
        # /subscriptions/<id>/providers/<namespace>/<type> lists that type in every group.
        if len(parts) == 6 and parts[3] == "providers":
            kind = f"/providers/{parts[4]}/{parts[5]}/"
            return [
                doc
                for k, doc in sorted(self.resources.items())
                if k.startswith(f"/subscriptions/{parts[2]}/")
                and kind in k
                and k.count("/") == key.count("/") + 3
            ]
        depth = key.count("/") + 1
        found = [
            doc
            for k, doc in sorted(self.resources.items())
            if k.startswith(key + "/") and k.count("/") == depth
        ]
        # A collection is a path whose last segment is a resource type, not a name.
        last = key.rsplit("/", 1)[-1]
        if found or last in _COLLECTIONS:
            return found
        return None

    def _page(self, request, path: str, items: list[dict], url):
        start = int(parse_qs(url.query).get("skip", ["0"])[0])
        doc: dict = {"value": items[start : start + self.page_size]}
        if start + self.page_size < len(items):
            doc["nextLink"] = f"https://{HOST}{path}?api-version=x&skip={start + self.page_size}"
        return _response(request, 200, doc)


_COLLECTIONS = {
    "runcommands",
    "dnszones",
    "roleassignments",
    "federatedidentitycredentials",
    "resourcegroups",
    "vaults",
    "storageaccounts",
}
