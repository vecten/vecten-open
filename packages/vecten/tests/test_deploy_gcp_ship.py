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
