"""The Google Cloud REST client: paging, retries, long operations and the names it works with."""

from __future__ import annotations

import hashlib

import pytest

from vecten.deploy.gcp.api import IAM, Api, GoogleError
from vecten.deploy.gcp.policies import Grant, grants_of, reconciled, with_grants
from vecten.deploy.names import gcp_bucket_name, gcp_host_accounts
from vecten_shared.output import Failure

DISABLED = {"error": {"code": 403, "details": [{"reason": "SERVICE_DISABLED"}]}}


class Scripted(Api):
    """Answers in order; keeps what was asked."""

    def __init__(self, *answers):
        self.now = 0.0
        super().__init__("example-project", sleep=self._wait, clock=lambda: self.now)
        self.answers = list(answers)
        self.asked: list[tuple] = []

    def _wait(self, seconds: float) -> None:
        self.now += seconds

    def _send(self, method, url, body, params):
        self.asked.append((method, url, params))
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


@pytest.fixture(autouse=True)
def signed(monkeypatch):
    from vecten_shared import google_clients

    monkeypatch.setattr(google_clients, "session", lambda info=None, *, token=None: None)


def test_pages_are_followed():
    api = Scripted((200, {"items": [{"a": 1}], "nextPageToken": "n"}), (200, {"items": [{"a": 2}]}))
    assert api.listed("https://x.googleapis.com/y", "items", {"q": 1}) == [{"a": 1}, {"a": 2}]
    assert api.asked[1][2] == {"q": 1, "pageToken": "n"}


def test_a_read_is_tried_again_and_a_write_is_not():
    api = Scripted((503, None), (200, {"a": 1}))
    assert api.get("https://x.googleapis.com/y") == {"a": 1}
    api = Scripted((503, None), (200, {"a": 1}))
    with pytest.raises(GoogleError):
        api.request("POST", "https://x.googleapis.com/y", {})
    assert len(api.asked) == 1


def test_a_write_over_quota_waits_for_the_next_minute_and_gives_up_in_the_end():
    api = Scripted((429, None), (429, None), (200, {"a": 1}))
    assert api.request("POST", "https://x.googleapis.com/y", {}) == {"a": 1}
    api = Scripted((429, None))
    with pytest.raises(GoogleError):
        api.request("POST", "https://x.googleapis.com/y", {})
    assert 60 < api.now <= 200


def test_a_call_waits_for_an_api_just_enabled_but_not_for_one_left_off():
    api = Scripted((403, DISABLED))
    with pytest.raises(GoogleError) as caught:
        api.get("https://x.googleapis.com/y")
    assert caught.value.disabled_api and len(api.asked) == 1

    api = Scripted(
        (200, {}), (200, {"name": "operations/1", "done": True}), (403, DISABLED), (200, {"a": 1})
    )
    assert api.enable(("dns",)) == ["dns"]
    assert api.get("https://x.googleapis.com/y") == {"a": 1}


def test_a_failed_operation_and_one_that_never_ends_are_errors():
    operation = {"name": "projects/1/operations/2"}
    failed = {**operation, "done": True, "error": {"code": 9, "status": "FAILED_PRECONDITION"}}
    with pytest.raises(GoogleError):
        Scripted((200, failed)).finish(IAM, operation)
    with pytest.raises(Failure, match="did not finish"):
        Scripted((200, operation)).finish(IAM, operation)


def test_grants_survive_a_round_trip_and_others_are_left_alone():
    plain = Grant("roles/a", "user:x@example.com")
    limited = Grant("roles/a", "user:x@example.com", "t", "resource.name == 'n'", "why")
    policy = with_grants({"etag": "e", "auditConfigs": [1]}, {plain, limited})
    assert grants_of(policy) == {plain, limited}
    assert (policy["etag"], policy["auditConfigs"], policy["version"]) == ("e", [1], 3)

    mine, stale = "serviceAccount:m@p", Grant("roles/b", "deleted:serviceAccount:m@p?uid=1")
    wanted = {Grant("roles/c", mine)}
    current = {plain, stale, Grant("roles/old", mine)}
    assert reconciled(current, wanted, {mine}) == {plain, *wanted}


def test_names_fit_googles_limits():
    for host in ("main", "platform", "mcp"):
        assert all(6 <= len(a) <= 30 and a.startswith("vecten-") for a in gcp_host_accounts(host))
    name = gcp_bucket_name("a" * 40, "production-europe", "artifacts", "example-project")
    assert len(name) <= 63
    assert name != gcp_bucket_name("a" * 40, "production-europe", "artifacts", "other-project")
    # The value the Terraform module's own test expects for the same inputs.
    digest = hashlib.sha256(b"example-project").hexdigest()[:8]
    artifacts = gcp_bucket_name("acme", "prod", "artifacts", "example-project")
    assert artifacts == f"vecten-acme-prod-artifacts-{digest}"
    with pytest.raises(Failure):
        gcp_bucket_name("acme", "prod", "other", "example-project")
