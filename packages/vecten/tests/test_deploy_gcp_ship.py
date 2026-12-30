"""Google Cloud's ship: what it adds to the pull protocol, which Scaleway's tests cover."""

from __future__ import annotations

import json
import tarfile
from io import BytesIO
from types import SimpleNamespace

import pytest

from vecten.deploy.gcp import control as control_mod
from vecten.deploy.gcp import ship as ship_mod
from vecten.deploy.gcp import sql
from vecten.deploy.gcp.control import GcpControlPlane
from vecten_shared.config import load_config, save_config
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider.environment import EnvironmentOutputs

from .deploy_fixtures import COMMIT, render_aws, set_facts
from .scaleway_fakes import FakeTime, FakeWatcher, scaleway_outputs

PREVIOUS = b"the bundle that was healthy"
OLD = "fedcba9876543210fedcba9876543210fedcba98"
BUCKET = "vecten-acme-prod-artifacts-0123abcd"
AIRFLOW_URL = "https://airflow.data.acme.com/api/v2/monitor/health"
MCP_URL = "https://mcp.data.acme.com/health"
AUTHORITY = b"-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"


class Bucket:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.written: list[str] = []
        self.on_put = []

    def get(self, key):
        return self.objects.get(key)

    def put(self, key, data):
        self.written.append(key)
        self.objects[key] = data
        for watching in self.on_put:
            watching(f"gs://{BUCKET}", key, data)

    def put_file(self, key, path):
        self.put(key, path.read_bytes())

    def delete(self, key):
        self.objects.pop(key, None)

    def pointer(self, host):
        body = self.objects.get(f"bundles/{host}/pointer.json")
        return None if body is None else json.loads(body)


class WatchedStorage:
    """The bucket as the fake watcher writes to it, so `Bucket.written` lists the CLI's alone.

    Each host here runs the one component it is named after, which the fake files a status by.
    """

    def __init__(self, bucket):
        self.bucket = bucket
        self.on_put = bucket.on_put

    def put(self, _name, key, body):
        component, _, commit = key.split("/")
        self.bucket.objects[f"ship-status/{component}/{commit}"] = body


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = render_aws(tmp_path / "proj", cloud="scaleway")
    set_facts(root, bootstrapped=True, cloud_ids={"project": "example-project"})
    config = load_config(root)
    assert config.deploy is not None
    config.deploy.cloud = "gcp"
    save_config(root, config)
    raw = {
        **scaleway_outputs(),
        "region": "europe-west3",
        "bucket": f"gs://{BUCKET}",
        "secret_prefix": "vecten-acme-prod",
    }
    bucket, time = Bucket(), FakeTime()
    opened, regions, polls, failing = [], [], [], set()

    def fetch(region):
        regions.append(region)
        return AUTHORITY

    def poll(url, timeout, **kwargs):
        polls.append((url, timeout))
        return url not in failing

    monkeypatch.setattr(control_mod, "open_gcs_store", lambda url: opened.append(url) or bucket)
    monkeypatch.setattr(sql, "fetch_ca_bundle", fetch)
    monkeypatch.setattr(ship_mod, "sleep", time.sleep)
    monkeypatch.setattr(ship_mod, "clock", time.clock)
    monkeypatch.setattr(ship_mod, "poll", poll)
    watcher = FakeWatcher(SimpleNamespace(on_user_data=[]), WatchedStorage(bucket), raw)  # ty: ignore[invalid-argument-type]  # stands in for Scaleway's fakes
    plane = GcpControlPlane(root, "prod")
    outputs = EnvironmentOutputs.model_validate(raw)
    return SimpleNamespace(
        ship=lambda commit=COMMIT: plane.ship_hosts(root, config, "prod", outputs, commit),
        bucket=bucket,
        time=time,
        opened=opened,
        regions=regions,
        polls=polls,
        failing=failing,
        watcher=watcher,
        plane=plane,
    )


def _shipped_before(env, host, commit=OLD):
    env.bucket.objects[f"bundles/{host}/{commit}.tar.gz"] = PREVIOUS
    doc = {"commit": commit, "requested_at": "2026-10-01T00:00:00.000000Z"}
    env.bucket.objects[f"bundles/{host}/pointer.json"] = json.dumps(doc).encode()
    env.watcher.running[host] = commit


def test_each_host_pulls_its_bundle_setup_host_first(env):
    env.watcher.volumes[("mcp", COMMIT)] = ["acme-prod_old-data"]
    assert env.ship() == ["mcp", "platform"]
    assert env.opened == [f"gs://{BUCKET}"]
    # Neither a lock nor a key: the VMs hold their own accounts.
    assert env.bucket.written == [
        f"bundles/mcp/{COMMIT}.tar.gz",
        "bundles/mcp/pointer.json",
        f"bundles/platform/{COMMIT}.tar.gz",
        "bundles/platform/pointer.json",
    ]
    assert env.polls == [(MCP_URL, 900), (AIRFLOW_URL, 900)]
    assert env.plane.orphaned_volumes == {"mcp": ["acme-prod_old-data"], "platform": []}


def test_a_bundle_carries_the_regions_authorities_and_the_hosts_runtime_account(env):
    env.ship()
    assert env.regions == ["europe-west3"]
    body = env.bucket.objects[f"bundles/platform/{COMMIT}.tar.gz"]
    with tarfile.open(fileobj=BytesIO(body)) as archive:

        def read(name):
            member = archive.extractfile(name)
            assert member is not None
            return member.read()

        for key in ("state", "warehouse"):
            assert read(f".vecten/ship/postgres-ca/{key}.pem") == AUTHORITY
        host = json.loads(read(".vecten/ship/host.json"))
    assert host["cloud"] == "gcp" and host["bucket"] == f"gs://{BUCKET}"
    assert host["runtime_account"] == (
        "vecten-platform-run@example-project.iam.gserviceaccount.com"
    )


def test_no_authorities_send_nothing(env, monkeypatch):
    def refused(region):
        raise Failure(ExitCode.TOOL_FAILED, "downloading failed")

    monkeypatch.setattr(sql, "fetch_ca_bundle", refused)
    with pytest.raises(Failure, match="downloading failed"):
        env.ship()
    assert env.bucket.written == []


def test_a_status_in_a_folder_containers_write_is_not_read(env):
    env.watcher.silent.add("mcp")

    def forge(_bucket, key, body):
        if key == "bundles/mcp/pointer.json":
            doc = {"ok": True, "requested_at": json.loads(body)["requested_at"]}
            env.bucket.objects[f"mcp/ship-status/{COMMIT}.json"] = json.dumps(doc).encode()

    env.bucket.on_put.append(forge)
    with pytest.raises(Failure, match="did not pick up"):
        env.ship()


def test_an_earlier_status_of_the_same_commit_is_not_this_ships_answer(env):
    env.watcher.silent.add("mcp")
    _shipped_before(env, "mcp", COMMIT)
    stale = {"ok": True, "line": "shipped", "requested_at": "2026-10-01T00:00:00.000000Z"}
    env.bucket.objects[f"ship-status/mcp/{COMMIT}.json"] = json.dumps(stale).encode()
    with pytest.raises(Failure) as caught:
        env.ship()
    message = caught.value.message
    assert "did not pick up" in message and "vecten-watch.timer" in message
    assert "key" not in message
    # A VM the last apply replaced may still be booting, whatever its pointer says.
    assert "within 900 s" in message and env.time.now >= 900
    assert not any(key.startswith("bundles/platform/") for key in env.bucket.written)


def test_a_failed_ship_names_the_running_release_and_no_secret(env, monkeypatch):
    _shipped_before(env, "mcp")
    monkeypatch.setattr(
        control_mod.GcpRuntimeProvider,
        "get_secret",
        lambda self, name: '{"username": "u", "password": "s3cr3t-pw"}',
    )
    outputs = EnvironmentOutputs.model_validate(env.watcher.outputs)
    env.plane.master_credential(outputs.postgres["state"])
    line = f"vecten agent: login with s3cr3t-pw failed; rolled back to {OLD}"
    env.watcher.results[("mcp", COMMIT)] = (False, line)
    with pytest.raises(Failure) as caught:
        env.ship()
    assert "login with *** failed" in caught.value.message
    assert caught.value.details["rolled_back"] is True
    assert env.bucket.pointer("mcp")["commit"] == OLD


def test_a_rejected_first_ship_leaves_no_pointer(env):
    env.watcher.results[("mcp", COMMIT)] = (False, "vecten agent: no previous release")
    with pytest.raises(Failure):
        env.ship()
    assert env.bucket.pointer("mcp") is None


def test_a_component_that_stays_unhealthy_is_rolled_back(env):
    _shipped_before(env, "mcp")
    env.failing.add(MCP_URL)
    with pytest.raises(Failure) as caught:
        env.ship()
    assert f"host mcp is back on {OLD}" in caught.value.message
    assert env.watcher.running["mcp"] == OLD


def _shipped_archives(env):
    """The archive the host would pull at each pointer the CLI writes."""
    pulled = []

    def look(_bucket, key, body):
        if key == "bundles/mcp/pointer.json":
            doc = json.loads(body)
            archive = env.bucket.objects[f"bundles/mcp/{doc['commit']}.tar.gz"]
            pulled.append((archive == PREVIOUS, doc["force"]))

    env.bucket.on_put.insert(0, look)
    return pulled


@pytest.mark.parametrize("failure", ["unhealthy", "rejected", "silent"])
def test_the_same_commit_shipped_again_rolls_back_to_its_earlier_bundle(env, failure):
    _shipped_before(env, "mcp", COMMIT)
    pulled = _shipped_archives(env)
    if failure == "unhealthy":
        env.failing.add(MCP_URL)
    elif failure == "rejected":
        env.watcher.results[("mcp", COMMIT)] = (False, "vecten agent: boom", COMMIT)
    else:
        env.watcher.silent.add("mcp")
    with pytest.raises(Failure):
        env.ship()
    # Forced, because the host may run the new bundle under the same commit.
    assert pulled == [(False, True), (True, True)]


def test_an_agent_back_on_an_unhealthy_release_is_sent_the_healthy_one(env):
    env.ship(OLD)
    env.failing.add(MCP_URL)
    with pytest.raises(Failure, match=f"back on {OLD}"):
        env.ship()
    env.failing.clear()
    healthy = env.bucket.objects[f"bundles/mcp/{OLD}.tar.gz"]
    # Shipped again, the good commit fails to start and the agent restores the unhealthy one.
    pointed = []

    def restores(_bucket, key, body):
        if key == "bundles/mcp/pointer.json":
            pointed.append(json.loads(body)["commit"])
            if len(pointed) > 1:
                env.watcher.results.clear()

    env.bucket.on_put.insert(0, restores)
    line = f"vecten agent: compose up failed; rolled back to {COMMIT}"
    env.watcher.results[("mcp", OLD)] = (False, line, COMMIT)
    with pytest.raises(Failure) as caught:
        env.ship(OLD)
    assert caught.value.message.endswith(f"; host mcp is back on {OLD}")
    assert env.bucket.pointer("mcp")["commit"] == OLD and env.watcher.running["mcp"] == OLD
    assert env.bucket.objects[f"bundles/mcp/{OLD}.tar.gz"] == healthy


def test_a_rejected_first_ship_trusts_no_release_the_host_reports(env):
    env.watcher.results[("mcp", COMMIT)] = (False, f"vecten agent: x; rolled back to {OLD}", OLD)
    with pytest.raises(Failure):
        env.ship()
    assert env.bucket.pointer("mcp") is None


def test_a_commit_whose_bundle_is_gone_has_nothing_to_roll_back_to(env):
    _shipped_before(env, "mcp", COMMIT)
    del env.bucket.objects[f"bundles/mcp/{COMMIT}.tar.gz"]
    env.failing.add(MCP_URL)
    with pytest.raises(Failure, match="no earlier release to roll back to"):
        env.ship()
    assert env.bucket.pointer("mcp") is None


def _failing_status_reads(env, monkeypatch, times):
    read, left = env.bucket.get, [times]

    def get(key):
        if key.startswith("ship-status/") and left[0]:
            left[0] -= 1
            raise Failure(ExitCode.TOOL_FAILED, "Cloud Storage download failed: HTTP 503")
        return read(key)

    monkeypatch.setattr(env.bucket, "get", get)


def test_a_status_read_that_fails_for_a_while_does_not_end_the_ship(env, monkeypatch):
    _failing_status_reads(env, monkeypatch, 3)
    assert env.ship() == ["mcp", "platform"]


@pytest.mark.parametrize("before", [OLD, COMMIT, None])
def test_a_status_that_stays_unreadable_puts_the_last_good_release_back(env, monkeypatch, before):
    if before:
        _shipped_before(env, "mcp", before)
    _failing_status_reads(env, monkeypatch, 10_000)
    with pytest.raises(Failure, match="HTTP 503"):
        env.ship()
    pointer = env.bucket.pointer("mcp")
    if before is None:
        assert pointer is None
    else:
        assert (pointer["commit"], pointer["force"]) == (before, before == COMMIT)
        assert env.bucket.objects[f"bundles/mcp/{before}.tar.gz"] == PREVIOUS


def test_an_interrupted_health_check_puts_the_last_good_release_back(env, monkeypatch):
    _shipped_before(env, "mcp")

    def interrupted(url, timeout, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(ship_mod, "poll", interrupted)
    with pytest.raises(KeyboardInterrupt):
        env.ship()
    assert env.bucket.pointer("mcp")["commit"] == OLD


@pytest.mark.parametrize("ended", ["unreadable", "unhealthy", "rejected"])
def test_a_pointer_that_cannot_be_put_back_is_named(env, monkeypatch, ended):
    _shipped_before(env, "mcp")
    if ended == "unreadable":
        _failing_status_reads(env, monkeypatch, 10_000)
    elif ended == "unhealthy":
        env.failing.add(MCP_URL)
    else:
        env.watcher.results[("mcp", COMMIT)] = (False, "vecten agent: boom")
    write = env.bucket.put

    def put(key, data):
        if key.endswith("pointer.json") and json.loads(data)["commit"] == OLD:
            raise Failure(ExitCode.TOOL_FAILED, "Cloud Storage upload failed: HTTP 503")
        write(key, data)

    monkeypatch.setattr(env.bucket, "put", put)
    with pytest.raises(Failure) as caught:
        env.ship()
    message = caught.value.message
    assert f"bundles/mcp/pointer.json may name {COMMIT}" in message
    reason = {"unreadable": "download failed", "unhealthy": "healthy at", "rejected": "boom"}
    assert reason[ended] in message
