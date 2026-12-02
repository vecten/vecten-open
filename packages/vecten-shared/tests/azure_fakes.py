"""Azure Blob Storage and Key Vault in process, behind the real SDK clients.

`FakeAzure` is a `requests` adapter. Mounted on the session of a real `RequestsTransport`, it
answers what the SDKs send, so every request the code makes goes through the SDK's own
pipeline, signing included, before it reaches the fake.
"""

from __future__ import annotations

import email.utils
import io
import json
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
import requests
from requests.adapters import BaseAdapter
from requests.structures import CaseInsensitiveDict

TOKEN = "fake-azure-token"
TENANT = "00000000-0000-0000-0000-000000000000"
LAST_MODIFIED = email.utils.formatdate(0, usegmt=True)
_BLOB_HOST = re.compile(r"(?P<account>[a-z0-9]+)\.blob\.core\.windows\.net")
_VAULT_HOST = re.compile(r"(?P<vault>[A-Za-z0-9-]+)\.vault\.azure\.net")


@dataclass
class FakeCredential:
    scopes: list[str] = field(default_factory=list)

    def get_token(self, *scopes, **kwargs):
        from azure.core.credentials import AccessToken

        self.scopes.extend(scopes)
        return AccessToken(TOKEN, 2**31 - 1)


def _response(request, status: int, body: bytes = b"", headers: dict | None = None):
    response = requests.Response()
    response.status_code = status
    response.headers = CaseInsensitiveDict(headers or {})
    response.headers.setdefault("Content-Length", str(len(body)))
    response._content = body
    response._content_consumed = True
    response.raw = io.BytesIO(body)
    response.request = request
    response.url = request.url
    response.reason = "fake"
    return response


def _error(request, status: int, code: str, message: str = "") -> requests.Response:
    # Azure always sends a message; the SDK builds its own from it.
    message = message or f"{code} (fake)"
    body = f"<?xml version='1.0'?><Error><Code>{code}</Code><Message>{message}</Message></Error>"
    return _response(
        request,
        status,
        body.encode(),
        {"x-ms-error-code": code, "Content-Type": "application/xml"},
    )


class FakeAzure(BaseAdapter):
    def __init__(self) -> None:
        super().__init__()
        # (account, container) -> {blob name: bytes}
        self.blobs: dict[tuple[str, str], dict[str, bytes]] = {}
        # vault name -> {secret name: [values, oldest first]}
        self.vaults: dict[str, dict[str, list[str]]] = {}
        # (vault, secret name) -> the latest version's content type, as Terraform sets on a
        # placeholder; a version a write adds carries none
        self.content_types: dict[tuple[str, str], str] = {}
        self.calls: list[tuple[str, str, str | None]] = []
        # status, error code and message every request answers with, when set
        self.fail: tuple[int, str, str] | None = None
        # vaults that refuse every request, as Key Vault refuses an identity holding no role there
        self.forbidden: set[str] = set()
        self.page_size = 2
        # (account, container) -> leased blob names; (account, container, blob) -> metadata
        self.leases: dict[tuple[str, str], set[str]] = {}
        # (account, container, blob) -> the lease ID that holds it; every lease call, in order
        self.lease_ids: dict[tuple[str, str, str], str] = {}
        self.lease_actions: list[tuple[str | None, str]] = []
        self.delegation_keys: list[tuple[str, object]] = []
        self.metadata: dict[tuple[str, str, str], dict[str, str]] = {}
        self.credential = FakeCredential()

    def container(self, account: str, container: str) -> dict[str, bytes]:
        return self.blobs.setdefault((account, container), {})

    def install(self, monkeypatch: pytest.MonkeyPatch) -> FakeAzure:
        from azure.core.pipeline.transport import RequestsTransport

        from vecten_shared import azure_clients

        session = requests.Session()
        session.mount("https://", self)
        transport = RequestsTransport(session=session, session_owner=False)
        monkeypatch.setattr(azure_clients, "TRANSPORT", transport)
        monkeypatch.setattr(azure_clients, "credential", lambda: self.credential)
        return self

    def close(self) -> None:
        pass

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        url = urlsplit(request.url)
        auth = request.headers.get("Authorization")
        self.calls.append((request.method, f"{url.scheme}://{url.netloc}{url.path}", auth))
        if blob := _BLOB_HOST.fullmatch(url.hostname or ""):
            if self.fail:
                return _error(request, *self.fail)
            return self._blob(request, blob["account"], unquote(url.path))
        if vault := _VAULT_HOST.fullmatch(url.hostname or ""):
            return self._vault(request, vault["vault"], url)
        return _response(request, 404)

    def _blob(self, request, account: str, path: str):
        query = parse_qs(urlsplit(request.url).query)
        if query.get("comp") == ["userdelegationkey"]:
            self.delegation_keys.append((account, request.body))
            body = (
                '<?xml version="1.0" encoding="utf-8"?><UserDelegationKey>'
                "<SignedOid>operator-oid</SignedOid><SignedTid>tenant-1</SignedTid>"
                "<SignedStart>2026-11-30T12:00:00Z</SignedStart>"
                "<SignedExpiry>2026-11-30T18:00:00Z</SignedExpiry>"
                "<SignedService>b</SignedService><SignedVersion>2023-11-03</SignedVersion>"
                "<Value>c2lnbmluZy1rZXk=</Value></UserDelegationKey>"
            )
            return _response(request, 200, body.encode(), {"Content-Type": "application/xml"})
        container, _, name = path.lstrip("/").partition("/")
        if (account, container) not in self.blobs:
            return _error(request, 404, "ContainerNotFound")
        blobs = self.blobs[(account, container)]
        query = parse_qs(urlsplit(request.url).query)
        if not name and query.get("comp") == ["list"]:
            return self._list_blobs(request, container, blobs, query.get("prefix", [""])[0])
        if request.method == "PUT" and query.get("comp") == ["lease"]:
            return self._lease(request, account, container, name)
        if request.method == "PUT" and query.get("comp") == ["metadata"]:
            if not self._holds(request, account, container, name):
                return _response(request, 412, headers={"x-ms-error-code": "LeaseIdMissing"})
            self.metadata[(account, container, name)] = {
                k[len("x-ms-meta-") :]: v
                for k, v in request.headers.items()
                if k.lower().startswith("x-ms-meta-")
            }
            return _response(request, 200, headers={"ETag": '"1"', "Last-Modified": LAST_MODIFIED})
        if request.method == "PUT" and not self._holds(request, account, container, name):
            return _response(request, 412, headers={"x-ms-error-code": "LeaseIdMissing"})
        if (
            request.method == "PUT"
            and request.headers.get("If-None-Match") == "*"
            and name in blobs
        ):
            return _error(request, 409, "BlobAlreadyExists")
        if request.method == "PUT":
            body = request.body or b""
            blobs[name] = body if isinstance(body, bytes) else body.encode()
            return _response(request, 201, headers={"ETag": '"1"', "Last-Modified": LAST_MODIFIED})
        if request.method in ("HEAD", "DELETE") and name not in blobs:
            # A HEAD answer has no body, so the code travels in the header alone.
            return _response(request, 404, headers={"x-ms-error-code": "BlobNotFound"})
        if request.method == "DELETE":
            del blobs[name]
            return _response(request, 202)
        if request.method == "HEAD":
            leased = name in self.leases.get((account, container), set())
            headers = {
                "ETag": '"1"',
                "Last-Modified": LAST_MODIFIED,
                "x-ms-blob-type": "BlockBlob",
                "x-ms-lease-state": "leased" if leased else "available",
                "x-ms-lease-status": "locked" if leased else "unlocked",
                "Content-Length": str(len(blobs[name])),
            }
            for key, value in self.metadata.get((account, container, name), {}).items():
                headers[f"x-ms-meta-{key}"] = value
            return _response(request, 200, b"", headers)
        if request.method == "GET":
            if name not in blobs:
                return _error(request, 404, "BlobNotFound")
            data = blobs[name]
            headers = {
                "ETag": '"1"',
                "Last-Modified": LAST_MODIFIED,
                "x-ms-blob-type": "BlockBlob",
                "Content-Type": "application/octet-stream",
            }
            if not data:
                # Azure refuses a range on an empty blob; the SDK then reads without one.
                if request.headers.get("x-ms-range") or request.headers.get("Range"):
                    return _response(
                        request,
                        416,
                        b"",
                        {"x-ms-error-code": "InvalidRange", "Content-Range": "bytes */0"},
                    )
                return _response(request, 200, data, headers)
            headers["Content-Range"] = f"bytes 0-{len(data) - 1}/{len(data)}"
            return _response(request, 206, data, headers)
        return _response(request, 405)

    def _holds(self, request, account: str, container: str, name: str) -> bool:
        held = self.lease_ids.get((account, container, name))
        return held is None or request.headers.get("x-ms-lease-id") == held

    def _lease(self, request, account: str, container: str, name: str):
        if name not in self.blobs[(account, container)]:
            return _response(request, 404, headers={"x-ms-error-code": "BlobNotFound"})
        action = request.headers.get("x-ms-lease-action")
        key = (account, container, name)
        self.lease_actions.append((action, name))
        headers = {"ETag": '"1"', "Last-Modified": LAST_MODIFIED}
        if action == "acquire":
            if key in self.lease_ids:
                return _response(request, 409, headers={"x-ms-error-code": "LeaseAlreadyPresent"})
            lease_id = (
                request.headers.get("x-ms-proposed-lease-id") or f"lease-{len(self.lease_actions)}"
            )
            self.lease_ids[key] = lease_id
            self.leases.setdefault((account, container), set()).add(name)
            return _response(request, 201, headers=headers | {"x-ms-lease-id": lease_id})
        if not self._holds(request, account, container, name) or key not in self.lease_ids:
            return _response(
                request, 409, headers={"x-ms-error-code": "LeaseIdMismatchWithLeaseOperation"}
            )
        if action == "renew":
            return _response(request, 200, headers=headers | {"x-ms-lease-id": self.lease_ids[key]})
        if action == "release":
            del self.lease_ids[key]
            self.leases[(account, container)].discard(name)
            return _response(request, 200, headers=headers)
        return _response(request, 400, headers={"x-ms-error-code": "InvalidHeaderValue"})

    def _list_blobs(self, request, container: str, blobs: dict, prefix: str):
        items = "".join(
            f"<Blob><Name>{name}</Name><Properties><Creation-Time>{LAST_MODIFIED}"
            f"</Creation-Time><Last-Modified>{LAST_MODIFIED}</Last-Modified><Etag>0x1</Etag>"
            f"<Content-Length>{len(data)}</Content-Length><BlobType>BlockBlob</BlobType>"
            "</Properties></Blob>"
            for name, data in sorted(blobs.items())
            if name.startswith(prefix)
        )
        body = (
            '<?xml version="1.0" encoding="utf-8"?><EnumerationResults ContainerName="'
            f'{container}"><Prefix>{prefix}</Prefix><Blobs>{items}</Blobs><NextMarker />'
            "</EnumerationResults>"
        )
        return _response(request, 200, body.encode(), {"Content-Type": "application/xml"})

    def _vault(self, request, vault: str, url):
        if not request.headers.get("Authorization"):
            challenge = (
                f'Bearer authorization="https://login.microsoftonline.com/{TENANT}", '
                'resource="https://vault.azure.net"'
            )
            return _response(request, 401, headers={"WWW-Authenticate": challenge})
        if self.fail:
            status, code, message = self.fail
            body = json.dumps({"error": {"code": code, "message": message}}).encode()
            return _response(request, status, body, {"Content-Type": "application/json"})
        if vault in self.forbidden:
            return self._kv_error(request, 403, "Forbidden")
        secrets = self.vaults.get(vault)
        if secrets is None:
            return self._kv_error(request, 404, "VaultNotFound")
        parts = [part for part in url.path.split("/") if part]
        if parts == ["secrets"] and request.method == "GET":
            return self._list(request, vault, secrets, url)
        if len(parts) >= 2 and parts[0] == "secrets":
            name = parts[1]
            if request.method == "PUT":
                value = json.loads(request.body)["value"]
                secrets.setdefault(name, []).append(value)
                self.content_types.pop((vault, name), None)
                return self._bundle(request, vault, name, value)
            if request.method == "GET":
                if not secrets.get(name):
                    return self._kv_error(request, 404, "SecretNotFound")
                return self._bundle(request, vault, name, secrets[name][-1])
        return _response(request, 405)

    def _kv_error(self, request, status: int, code: str):
        body = json.dumps({"error": {"code": code, "message": f"{code} (fake)"}}).encode()
        return _response(request, status, body, {"Content-Type": "application/json"})

    def _bundle(self, request, vault: str, name: str, value: str):
        doc = {
            "value": value,
            "id": f"https://{vault}.vault.azure.net/secrets/{name}/1",
            "attributes": {"enabled": True},
        }
        if (vault, name) in self.content_types:
            doc["contentType"] = self.content_types[(vault, name)]
        return _response(
            request, 200, json.dumps(doc).encode(), {"Content-Type": "application/json"}
        )

    def _list(self, request, vault: str, secrets: dict, url):
        names = sorted(secrets)
        start = int(parse_qs(url.query).get("skip", ["0"])[0])
        page = names[start : start + self.page_size]
        doc: dict = {
            "value": [
                {
                    "id": f"https://{vault}.vault.azure.net/secrets/{name}",
                    "attributes": {},
                    **(
                        {"contentType": self.content_types[(vault, name)]}
                        if (vault, name) in self.content_types
                        else {}
                    ),
                }
                for name in page
            ]
        }
        if start + self.page_size < len(names):
            doc["nextLink"] = (
                f"https://{vault}.vault.azure.net/secrets?api-version=7.6"
                f"&skip={start + self.page_size}"
            )
        return _response(
            request, 200, json.dumps(doc).encode(), {"Content-Type": "application/json"}
        )
