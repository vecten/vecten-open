"""Cloud Storage and Secret Manager in process, behind the real clients.

`FakeGoogle` is a `requests` adapter mounted on the session the code under test gets, so the
storage library's own pipeline and the signing run before a request reaches the fake. The
answers for something absent are worded as Google words them.
"""

from __future__ import annotations

import base64
import io
import json
import re
from urllib.parse import parse_qs, unquote, urlsplit

import google.auth.credentials
import pytest
import requests
from google.auth.transport.requests import AuthorizedSession
from requests.adapters import BaseAdapter
from requests.structures import CaseInsensitiveDict
from urllib3 import HTTPResponse

TOKEN = "fake-google-token"
PROJECT_NUMBER = "123456789012"


class FakeCredentials(google.auth.credentials.Credentials):
    def __init__(self) -> None:
        super().__init__()
        self.token = TOKEN

    def refresh(self, request) -> None:
        self.token = TOKEN


def _response(request, status: int, body: bytes = b"", kind: str = "application/json"):
    response = requests.Response()
    response.status_code = status
    response.headers = CaseInsensitiveDict({"Content-Type": kind, "Content-Length": str(len(body))})
    response.raw = HTTPResponse(
        io.BytesIO(body), headers=dict(response.headers), status=status, preload_content=False
    )
    response.request = request
    response.url = request.url
    response.reason = "fake"
    return response


def _json(request, doc: dict, status: int = 200):
    return _response(request, status, json.dumps(doc).encode())


def _error(request, status: int, named: str, message: str = "fake"):
    error = {"code": status, "status": named, "message": message}
    return _json(request, {"error": error}, status)


class FakeGoogle(BaseAdapter):
    def __init__(self, project: str) -> None:
        super().__init__()
        self.project = project
        # bucket -> {object name: bytes}
        self.buckets: dict[str, dict[str, bytes]] = {}
        # secret ID -> its versions' values, oldest first
        self.secrets: dict[str, list[bytes]] = {}
        # secret IDs whose latest version is disabled
        self.disabled: set[str] = set()
        # how many reads of `latest` after a write still answer with the version before it
        self.lag = 0
        # after how many reads of `latest` another process adds a version, and its value
        self.overtake: tuple[int, bytes] | None = None
        self._stale: dict[str, int] = {}
        self.calls: list[tuple[str, str, str | None]] = []
        # status, error status and message every request answers with, when set
        self.fail: tuple[int, str, str] | None = None
        self.page_size = 2
        self.credentials = FakeCredentials()

    def install(self, monkeypatch: pytest.MonkeyPatch) -> FakeGoogle:
        from vecten_shared import google_clients

        def session(info=None, *, token=None, quota_project=None):
            made = AuthorizedSession(self.credentials)
            made.mount("https://", self)
            return made

        monkeypatch.setattr(google_clients, "credentials", lambda info=None: self.credentials)
        monkeypatch.setattr(google_clients, "session", session)
        return self

    def close(self) -> None:
        pass

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        url = urlsplit(request.url)
        self.calls.append(
            (
                request.method,
                f"{url.scheme}://{url.netloc}{url.path}",
                request.headers.get("Authorization"),
            )
        )
        if self.fail:
            return _error(request, *self.fail)
        if url.hostname == "storage.googleapis.com":
            return self._storage(request, url)
        if url.hostname == "secretmanager.googleapis.com":
            return self._secrets(request, url)
        return _error(request, 404, "NOT_FOUND")

    def _storage(self, request, url):
        path = url.path
        if path.startswith("/upload/"):
            bucket = path.split("/b/")[1].split("/")[0]
            if bucket not in self.buckets:
                return _error(request, 404, "NOT_FOUND", "The specified bucket does not exist.")
            metadata, data = _parts(request)
            name = json.loads(metadata)["name"]
            self.buckets[bucket][name] = data
            return _json(request, {"name": name, "bucket": bucket})
        bucket, _, name = path.split("/b/")[1].partition("/o/")
        if bucket not in self.buckets:
            text = b"The specified bucket does not exist."
            return _response(request, 404, text, "text/html; charset=UTF-8")
        name = unquote(name)
        if name not in self.buckets[bucket]:
            text = f"No such object: {bucket}/{name}".encode()
            return _response(request, 404, text, "text/html; charset=UTF-8")
        if request.method == "DELETE":
            del self.buckets[bucket][name]
            return _response(request, 204)
        return _response(request, 200, self.buckets[bucket][name], "application/octet-stream")

    def _secrets(self, request, url):
        root = f"/v1/projects/{self.project}/secrets"
        if not url.path.startswith(root):
            return _error(request, 403, "PERMISSION_DENIED")
        rest = url.path[len(root) :].lstrip("/")
        if not rest:
            return self._list(request, parse_qs(url.query))
        if rest.endswith(":addVersion"):
            secret = rest.removesuffix(":addVersion")
            versions = self.secrets.get(secret)
            if versions is None:
                return _error(request, 404, "NOT_FOUND")
            versions.append(base64.b64decode(json.loads(request.body)["payload"]["data"]))
            self._stale[secret] = self.lag
            return _json(request, {"name": _version(secret, len(versions)), "state": "ENABLED"})
        secret, _, version = rest.partition("/versions/")
        versions = self.secrets.get(secret)
        if not versions:
            return _error(request, 404, "NOT_FOUND")
        if version == "latest":
            return _json(request, {"state": "DISABLED" if secret in self.disabled else "ENABLED"})
        if secret in self.disabled:
            return _error(request, 400, "FAILED_PRECONDITION")
        if version == "latest:access" and self.overtake:
            reads, value = self.overtake
            self.overtake = (reads - 1, value) if reads else None
            if not reads:
                versions.append(value)
        number = len(versions)
        if version != "latest:access":
            number = int(version.removesuffix(":access"))
        elif self._stale.get(secret):
            self._stale[secret] -= 1
            number -= 1
        if not 1 <= number <= len(versions):
            return _error(request, 404, "NOT_FOUND")
        data = base64.b64encode(versions[number - 1]).decode()
        return _json(request, {"name": _version(secret, number), "payload": {"data": data}})

    def _list(self, request, query):
        start = int(query.get("pageToken", ["0"])[0])
        names = sorted(self.secrets)
        page = names[start : start + self.page_size]
        # Google names a secret by the project's number, whatever the request used.
        doc: dict = {"secrets": [{"name": f"projects/{PROJECT_NUMBER}/secrets/{n}"} for n in page]}
        if start + self.page_size < len(names):
            doc["nextPageToken"] = str(start + self.page_size)
        return _json(request, doc)


def _version(secret: str, number: int) -> str:
    return f"projects/{PROJECT_NUMBER}/secrets/{secret}/versions/{number}"


def _parts(request) -> list[bytes]:
    """The bodies of a multipart upload: the object's metadata and its bytes."""
    kind = request.headers["Content-Type"]
    kind = kind if isinstance(kind, bytes) else kind.encode()
    found = re.search(rb'boundary="?([^";]+)', kind)
    assert found is not None
    body = request.body if isinstance(request.body, bytes) else request.body.read()
    parts = body.split(b"--" + found[1])[1:-1]
    return [part.split(b"\r\n\r\n", 1)[1].removesuffix(b"\r\n") for part in parts]
