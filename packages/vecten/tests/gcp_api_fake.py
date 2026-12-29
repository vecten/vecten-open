"""Google Cloud's control plane in process, behind the real authorized session.

`FakeCloud` is a `requests` adapter, so requests are signed by the client the CLI uses before they
reach it. It keeps what bootstrap makes and answers as Google was seen to: a policy write with an
out-of-date etag is refused, so is one that names an account that does not exist, deleting an
account leaves `deleted:` entries in every policy, and a deleted pool, provider or role stays under
its name. A project makes at most five accounts a minute.
"""

from __future__ import annotations

import copy
import io
import json
from dataclasses import dataclass, field
from urllib.parse import parse_qs, unquote, urlsplit

import google.auth.credentials
import pytest
import requests
from google.auth.transport.requests import AuthorizedSession
from requests.adapters import BaseAdapter

OPERATOR_TOKEN = "fake-operator-token"
DEPLOY_TOKEN = "fake-deploy-token"
READS = (":getIamPolicy", ":testIamPermissions", ":generateAccessToken", ":batchGet")
# What the probes of the deploy account's rights ask for, by the role that holds it.
PERMISSIONS = {
    "roles/cloudsql.admin": "cloudsql.instances.create",
    "roles/compute.admin": "compute.instances.create",
    "roles/secretmanager.admin": "secretmanager.secrets.create",
    "roles/servicenetworking.networksAdmin": "servicenetworking.services.addPeering",
    "roles/storage.admin": "storage.buckets.create",
    "roles/iam.serviceAccountUser": "iam.serviceAccounts.actAs",
}


class Credentials(google.auth.credentials.Credentials):
    def __init__(self) -> None:
        super().__init__()
        self.token = OPERATOR_TOKEN

    def refresh(self, request) -> None:
        self.token = OPERATOR_TOKEN


class Raw(bytes):
    """An object's bytes, answered as they are."""


class Refused(Exception):
    def __init__(self, status: int, state: str, reason: str | None = None):
        super().__init__(state)
        self.status = status
        details = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason}]
        self.body = {
            "error": {
                "code": status,
                "status": state,
                "message": "a message that quotes the request",
                "details": details if reason else [],
            }
        }


@dataclass
class FakeCloud(BaseAdapter):
    project: str = "example-project"
    number: str = "123456789012"
    labels: dict = field(default_factory=dict)
    apis: set[str] = field(default_factory=lambda: {"serviceusage", "cloudresourcemanager"})
    policies: dict[str, dict] = field(default_factory=dict)
    accounts: dict[str, dict] = field(default_factory=dict)
    buckets: dict[str, dict] = field(default_factory=dict)
    objects: dict[tuple[str, str], bytes] = field(default_factory=dict)
    pools: dict[str, dict] = field(default_factory=dict)
    roles: dict[str, dict] = field(default_factory=dict)
    zones: dict[tuple[str, str], str] = field(default_factory=dict)
    # (method, path, body) in order, and which token signed each.
    calls: list[tuple[str, str, dict]] = field(default_factory=list)
    signed: list[tuple[str, str | None]] = field(default_factory=list)
    # Refusals still to give, by the end of the path.
    fail: dict[str, list[Refused]] = field(default_factory=dict)
    # The only method `fail` applies to, when set.
    fail_method: str | None = None
    slept: float = 0.0
    never_minted: bool = False
    # Cloud SQL: instances by name, each user's password, and the project's backups.
    instances: dict[str, dict] = field(default_factory=dict)
    passwords: dict[tuple[str, str], str] = field(default_factory=dict)
    backups: list[dict] = field(default_factory=list)
    backup_state: str = "SUCCESSFUL"
    operation_error: str | None = None
    secrets: dict[str, list[str]] = field(default_factory=dict)
    made_at: list[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        super().__init__()

    def install(self, monkeypatch: pytest.MonkeyPatch) -> FakeCloud:
        from vecten_shared import google_clients

        def session(info=None, *, token=None, quota_project=None):
            credentials = Credentials()
            if token is not None:
                credentials.token = token
            made = AuthorizedSession(credentials)
            made.mount("https://", self)
            return made

        monkeypatch.setattr(google_clients, "credentials", lambda info=None: Credentials())
        monkeypatch.setattr(google_clients, "session", session)
        return self

    def sleep(self, seconds: float) -> None:
        self.slept += seconds

    def clock(self) -> float:
        return self.slept

    @property
    def writes(self) -> list[tuple[str, str, dict]]:
        return [c for c in self.calls if c[0] != "GET" and not c[1].endswith(READS)]

    def grants(self, key: str = "project") -> set[tuple[str, str]]:
        bindings = self.policies.get(key, {}).get("bindings", [])
        return {(b["role"], m) for b in bindings for m in b["members"]}

    def conditions(self, key: str, member: str) -> dict[str, str]:
        return {
            b["role"]: b["condition"]["expression"]
            for b in self.policies.get(key, {}).get("bindings", [])
            if member in b["members"] and "condition" in b
        }

    def grant(self, key: str, role: str, member: str) -> None:
        policy = self.policies.setdefault(key, {"etag": "e0", "bindings": []})
        policy["bindings"].append({"role": role, "members": [member]})

    def delete_account(self, email: str) -> None:
        del self.accounts[email]
        self.policies.pop(f"account {email}", None)
        for policy in self.policies.values():
            for binding in policy["bindings"]:
                binding["members"] = [
                    f"deleted:{m}?uid=1" if m == f"serviceAccount:{email}" else m
                    for m in binding["members"]
                ]

    # --- transport -----------------------------------------------------------------------------

    def close(self) -> None:
        pass

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        url = urlsplit(request.url)
        path = f"{(url.hostname or '').partition('.')[0]}{unquote(url.path)}"
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        body = json.loads(request.body) if request.body else {}
        self.calls.append((request.method, path, copy.deepcopy(body)))
        self.signed.append((path, request.headers.get("Authorization")))
        try:
            for end, queue in self.fail.items():
                if path.endswith(end) and queue and self.fail_method in (None, request.method):
                    raise queue.pop(0)
            status, doc = 200, self.answer(request, path, query, body)
        except Refused as refused:
            status, doc = refused.status, refused.body
        response = requests.Response()
        response.status_code = status
        response._content = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
        response.raw = io.BytesIO(response._content)
        response.request, response.url = request, request.url
        return response

    def answer(self, request, path: str, query: dict, body: dict) -> dict | Raw:
        host, _, rest = path.partition("/")
        handler = {
            "cloudresourcemanager": self._projects,
            "serviceusage": self._services,
            "iam": self._iam,
            "iamcredentials": self._mint,
            "storage": self._storage,
            "dns": self._dns,
            "sqladmin": self._sql,
            "secretmanager": self._secrets,
        }[host]
        if host in ("cloudresourcemanager", "dns", "iam", "storage") and host not in self.apis:
            raise Refused(403, "PERMISSION_DENIED", "SERVICE_DISABLED")
        self.token = request.headers["Authorization"].removeprefix("Bearer ")
        return copy.deepcopy(handler(request.method, rest.partition("/")[2], query, body))

    # --- services ------------------------------------------------------------------------------

    def _policy(self, key: str, verb: str, body: dict) -> dict:
        policy = self.policies.setdefault(key, {"etag": "e0", "bindings": []})
        if verb == "getIamPolicy":
            return policy
        if verb == "testIamPermissions":
            assert self.token == DEPLOY_TOKEN
            deploy = f"serviceAccount:vecten-deploy@{self.project}.iam.gserviceaccount.com"
            held = {PERMISSIONS.get(r) for r, m in self.grants(key) if m == deploy}
            if any(r.endswith("/vectenDnsRecords") for r, m in self.grants(key) if m == deploy):
                held.add("dns.managedZones.get")
            return {"permissions": [p for p in body["permissions"] if p in held]}
        return self._write(key, policy, body["policy"])

    def _write(self, key: str, policy: dict, new: dict) -> dict:
        if new.get("etag") != policy["etag"]:
            raise Refused(409, "ABORTED")
        for binding in new["bindings"]:
            assert binding["members"]
            for member in binding["members"]:
                kind, _, email = member.partition(":")
                if kind == "serviceAccount" and email.startswith("vecten-"):
                    if email not in self.accounts:
                        raise Refused(400, "INVALID_ARGUMENT")
        assert new["version"] == 3
        self.policies[key] = {**new, "etag": f"e{int(policy['etag'][1:]) + 1}"}
        return self.policies[key]

    def _projects(self, method: str, rest: str, query: dict, body: dict) -> dict:
        name, _, verb = rest.removeprefix("projects/").partition(":")
        if name != self.project:
            raise Refused(403, "PERMISSION_DENIED")
        if verb:
            return self._policy("project", verb, body)
        if method == "PATCH":
            assert query["updateMask"] == "labels"
            self.labels = body["labels"]
            return {"name": "operations/label", "done": True}
        return {"name": f"projects/{self.number}", "state": "ACTIVE", "labels": self.labels}

    def _services(self, method: str, rest: str, query: dict, body: dict) -> dict:
        if rest.startswith("operations/"):
            return {"name": rest, "done": True}
        if rest.endswith(":batchEnable"):
            self.apis |= {s.partition(".")[0] for s in body["serviceIds"]}
            return {"name": "operations/enable"}
        on = [f"projects/{self.number}/services/{a}.googleapis.com" for a in self.apis]
        return {"services": [{"name": n, "state": "ENABLED"} for n in on]}

    def _iam(self, method: str, rest: str, query: dict, body: dict) -> dict:
        if "/workloadIdentityPools" in rest:
            return self._pools(method, rest, query, body)
        if "/roles" in rest:
            return self._roles(method, rest, query, body)
        assert "/keys" not in rest
        _, _, name = rest.partition("/serviceAccounts")
        if not name:
            email = f"{body['accountId']}@{self.project}.iam.gserviceaccount.com"
            assert email not in self.accounts and 6 <= len(body["accountId"]) <= 30
            if len([t for t in self.made_at if self.slept - t < 60]) >= 5:
                raise Refused(429, "RESOURCE_EXHAUSTED")
            self.made_at.append(self.slept)
            self.accounts[email] = body["serviceAccount"]
            # Google gives the new account what is left in its namesake's name.
            for policy in self.policies.values():
                for binding in policy["bindings"]:
                    binding["members"] = [
                        m.removeprefix("deleted:").partition("?")[0]
                        if m.startswith(f"deleted:serviceAccount:{email}?")
                        else m
                        for m in binding["members"]
                    ]
            return {"email": email}
        email, _, verb = name.strip("/").partition(":")
        if email not in self.accounts:
            raise Refused(404, "NOT_FOUND")
        if verb:
            return self._policy(f"account {email}", verb, body)
        if method == "DELETE":
            self.delete_account(email)
            return {}
        return self.accounts[email]

    def _pools(self, method: str, rest: str, query: dict, body: dict) -> dict:
        new = query.get("workloadIdentityPoolId") or query.get("workloadIdentityPoolProviderId")
        name, _, verb = (f"{rest}/{new}" if new else rest).partition(":")
        if new:
            if name in self.pools:
                raise Refused(409, "ALREADY_EXISTS")
            self.pools[name] = {"name": name, "state": "ACTIVE", **body}
        if name not in self.pools:
            raise Refused(404, "NOT_FOUND")
        if verb == "undelete":
            self.pools[name]["state"] = "ACTIVE"
        if method == "PATCH":
            self.pools[name] |= {k: body[k] for k in query["updateMask"].split(",")}
        return self.pools[name]

    def _roles(self, method: str, rest: str, query: dict, body: dict) -> dict:
        name, _, verb = rest.partition(":")
        if method == "POST" and not verb:
            name = f"{name}/{body['roleId']}"
            if name in self.roles:
                raise Refused(409, "ALREADY_EXISTS")
            self.roles[name] = {"name": name, **body["role"]}
        if name not in self.roles:
            raise Refused(404, "NOT_FOUND")
        if verb == "undelete":
            self.roles[name].pop("deleted")
        if method == "PATCH":
            self.roles[name]["includedPermissions"] = body["includedPermissions"]
        return self.roles[name]

    def _mint(self, method: str, rest: str, query: dict, body: dict) -> dict:
        email = rest.partition("/serviceAccounts/")[2].partition(":")[0]
        minters = self.grants(f"account {email}")
        if self.never_minted or not any("TokenCreator" in r for r, _ in minters):
            raise Refused(403, "PERMISSION_DENIED")
        return {"accessToken": DEPLOY_TOKEN}

    def _storage(self, method: str, rest: str, query: dict, body: dict) -> dict | Raw:
        rest = rest.removeprefix("v1/")
        if rest == "b":
            self.buckets[body["name"]] = {**body, "projectNumber": self.number}
            return self.buckets[body["name"]]
        name, _, tail = rest.removeprefix("b/").partition("/")
        if name not in self.buckets:
            raise Refused(404, "NOT_FOUND")
        if tail == "iam":
            policy = self.policies.setdefault(f"bucket {name}", {"etag": "e0", "bindings": []})
            return policy if method == "GET" else self._write(f"bucket {name}", policy, body)
        if tail:
            key = (name, tail.removeprefix("o/"))
            if key not in self.objects:
                raise Refused(404, "NOT_FOUND")
            return Raw(self.objects[key])
        if method == "PATCH":
            self.buckets[name] |= body
        return self.buckets[name]

    def _sql(self, method: str, rest: str, query: dict, body: dict) -> dict:
        kind, _, name = rest.removeprefix(f"projects/{self.project}/").partition("/")
        if kind == "operations":
            done: dict = {"name": name, "status": "DONE"}
            if self.operation_error:
                done["error"] = {"errors": [{"code": self.operation_error}]}
            return done
        if kind == "backups":
            if method == "GET":
                return {"backups": self.backups}
            # Google answers 404 to an instance named in full here.
            if body["instance"] not in self.instances:
                raise Refused(404, "NOT_FOUND")
            made = {"name": f"projects/{self.project}/backups/b{len(self.backups)}", **body}
            self.backups.append({**made, "state": self.backup_state})
            return {"name": "op-backup", "status": "PENDING"}
        name, _, tail = name.partition("/")
        if name not in self.instances:
            raise Refused(404, "NOT_FOUND")
        if tail == "users":
            assert method == "PUT" and query["name"] == body["name"]
            self.passwords[name, body["name"]] = body["password"]
            return {"name": "op-user", "status": "RUNNING"}
        return self.instances[name]

    def _secrets(self, method: str, rest: str, query: dict, body: dict) -> dict:
        name = rest.removeprefix(f"projects/{self.project}/secrets").strip("/")
        if not name:
            assert query["secretId"] not in self.secrets
            self.secrets[query["secretId"]] = []
            return {}
        name, _, version = name.partition("/versions/")
        name, _, verb = name.partition(":")
        if name not in self.secrets:
            raise Refused(404, "NOT_FOUND")
        values = self.secrets[name]
        if verb == "addVersion":
            values.append(body["payload"]["data"])
        elif not version:
            return {"name": name}
        elif not values:
            raise Refused(404, "NOT_FOUND")
        found = f"projects/{self.number}/secrets/{name}/versions/{len(values)}"
        return {"name": found, "state": "ENABLED", "payload": {"data": values[-1]}}

    def _dns(self, method: str, rest: str, query: dict, body: dict) -> dict:
        project, _, name = rest.removeprefix("v1/projects/").partition("/managedZones")
        if not name:
            wanted = query["dnsName"]
            found = [z for (p, z), d in self.zones.items() if p == project and d == wanted]
            return {"managedZones": [{"name": z, "visibility": "public"} for z in found]}
        zone, _, verb = name.strip("/").partition(":")
        if (project, zone) not in self.zones:
            raise Refused(404, "NOT_FOUND")
        if verb:
            return self._policy(f"zone {project}/{zone}", verb, body)
        return {"name": zone, "dnsName": self.zones[project, zone]}
