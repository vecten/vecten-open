import base64
import datetime
import json
import subprocess
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from .test_vm_apply import FakeRun, compose_calls, load_agent, outputs, stage

PROJECT = "example-project"
PREFIX = "vecten-acme-prod"
BUCKET = "gs://vecten-acme-prod-artifacts-0a1b2c3d"
RUNTIME = "vecten-mcp-run@example-project.iam.gserviceaccount.com"
METADATA = "http://169.254.169.254/computeMetadata/v1/instance/service-accounts/default/token"
WATCH = "http://169.254.169.254/computeMetadata/v1/instance/attributes/vecten-watch"
MINT = "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
SECRETS = f"https://secretmanager.googleapis.com/v1/projects/{PROJECT}/secrets/"
OBJECTS = "https://storage.googleapis.com/storage/v1/b/vecten-acme-prod-artifacts-0a1b2c3d/o/"
UPLOAD = "https://storage.googleapis.com/upload/storage/v1/b/vecten-acme-prod-artifacts-0a1b2c3d/o"
ADDRESS = "169.254.169.254"
DROP = ("DOCKER-USER", "-d", ADDRESS, "-j", "DROP")
DNS = [
    ("DOCKER-USER", "-d", ADDRESS, "-p", p, "--dport", "53", "-j", "RETURN") for p in ("tcp", "udp")
]


class FakeGoogle:
    """The metadata server, token minting, Secret Manager and Cloud Storage, with the rights
    the module and bootstrap give the setup host of a `standard` environment, `mcp`."""

    def __init__(self, components=("mcp",), now=1_800_000_000.0):
        self.now = now
        self.components = components
        self.calls = []
        self.issued = {"host": 0, "runtime": 0}
        self.secrets = {}
        self.host_names = set()
        self.objects = {}
        self.stale_reads = 0
        self.expiry_format = "%Y-%m-%dT%H:%M:%SZ"
        self.watch = settings()
        self.watch_status = 200

    def create(self, name, scope, *versions, host=False):
        stored = f"{PREFIX}-{scope}-{name}"
        self.secrets[stored] = list(versions)
        if host:
            self.host_names.add(stored)

    def versions(self, name, scope):
        return self.secrets[f"{PREFIX}-{scope}-{name}"]

    def __call__(self, method, url, headers=None, body=None, privileged=False):
        headers = headers or {}
        self.calls.append((method, url))
        if url == METADATA:
            assert method == "GET" and headers == {"Metadata-Flavor": "Google"}
            self.issued["host"] += 1
            doc = {"access_token": f"host-{self.issued['host']}", "expires_in": 3599}
            return 200, json.dumps(doc).encode()
        if url == WATCH:
            assert method == "GET" and headers == {"Metadata-Flavor": "Google"}
            return self.watch_status, json.dumps(self.watch).encode()
        who = headers["Authorization"][len("Bearer ") :].split("-")[0]
        if url.startswith(MINT):
            assert who == "host" and url == f"{MINT}{RUNTIME}:generateAccessToken"
            assert body and json.loads(body)["lifetime"] == "3600s"
            self.issued["runtime"] += 1
            stamp = datetime.datetime.fromtimestamp(self.now + 3600, datetime.UTC)
            doc = {
                "accessToken": f"runtime-{self.issued['runtime']}",
                "expireTime": stamp.strftime(self.expiry_format),
            }
            return 200, json.dumps(doc).encode()
        if url.startswith(SECRETS):
            return self._secret(method, unquote(url[len(SECRETS) :]), who, body)
        if url.startswith(OBJECTS):
            key = unquote(url[len(OBJECTS) :].split("?")[0])
            assert urlsplit(url).query == "alt=media"
            if not self._may_use(key, who, write=False):
                return 403, b"{}"
            return (200, self.objects[key]) if key in self.objects else (404, b"Not Found")
        if url.startswith(UPLOAD):
            query = parse_qs(urlsplit(url).query)
            assert method == "POST" and query["uploadType"] == ["media"]
            (key,) = query["name"]
            if not self._may_use(key, who, write=True):
                return 403, b"{}"
            self.objects[key] = body
            return 200, b"{}"
        raise AssertionError(f"unexpected request {method} {url}")

    def _may_use(self, key, who, write):
        folder = key.split("/")[0]
        if who == "host":
            return folder == "ship-status" or (folder == "bundles" and not write)
        return folder in self.components

    def _secret(self, method, path, who, body):
        denied = {"error": {"status": "PERMISSION_DENIED", "message": "caller s3cr3t-detail"}}
        stored = path.split("/")[0].split(":")[0]
        scope = stored[len(PREFIX) + 1 :].split("-")[0]
        held = scope == "setup" or stored in self.host_names
        if not (held if who == "host" else scope in self.components):
            return 403, json.dumps(denied).encode()
        if stored not in self.secrets:
            return 404, b'{"error": {"status": "NOT_FOUND"}}'
        versions = self.secrets[stored]
        if method == "POST":
            assert body and who == "host" and path.endswith(":addVersion")
            versions.append(base64.b64decode(json.loads(body)["payload"]["data"]).decode())
            return 200, json.dumps({"name": f"p/s/versions/{len(versions)}"}).encode()
        assert path.endswith("/versions/latest:access")
        served = len(versions)
        if self.stale_reads:
            self.stale_reads -= 1
            served -= 1
        if served < 1:
            return 404, b'{"error": {"status": "NOT_FOUND"}}'
        data = base64.b64encode(versions[served - 1].encode()).decode()
        doc = {"name": f"p/s/versions/{served}", "payload": {"data": data}}
        return 200, json.dumps(doc).encode()


def settings(**changed):
    return {
        "cloud": "gcp",
        "host": "mcp",
        "components": ["mcp"],
        "bucket": BUCKET,
        "region": "europe-west3",
        "project_id": PROJECT,
        "secret_prefix": PREFIX,
        "runtime_account": RUNTIME,
        **changed,
    }


@pytest.fixture
def fake():
    return FakeGoogle()


@pytest.fixture
def agent(tmp_path, monkeypatch, fake):
    module = load_agent()
    for name, path in {
        "LETSENCRYPT": "letsencrypt",
        "RUN_DIR": "run/vecten",
        "STATE_DIR": "state",
        "SYSTEMD_DIR": "systemd",
        "GUARD_AGENT": "guard/apply.py",
        "AGENT_COPY": "agent/apply.py",
        "WATCH_CONFIG": "etc/watch.json",
    }.items():
        monkeypatch.setattr(module, name, tmp_path / path)
    monkeypatch.setattr(module.time, "time", lambda: fake.now)
    monkeypatch.setattr(module.time, "sleep", lambda s: None)
    monkeypatch.setattr(module, "http", fake)
    return module


def backend(agent, fake, **changed):
    return agent.backend_for(settings(**changed), run=None, http=fake)


def test_the_runtime_account_reads_its_components_and_the_host_account_the_rest(agent, fake):
    fake.create("MCP_SIGNING_KEY", "mcp", "signing")
    fake.create("SETUP_STATE_ADMIN_PASSWORD", "setup", '{"username": "u"}')
    fake.create("AIRFLOW_DB_PASSWORD", "platform", "airflow", host=True)
    store = backend(agent, fake)
    assert store.read_secret("MCP_SIGNING_KEY") == "signing"
    assert store.read_reference("SETUP_STATE_ADMIN_PASSWORD") == '{"username": "u"}'
    assert store.read_secret("AIRFLOW_DB_PASSWORD") == "airflow"


def test_the_names_are_the_runtime_providers(agent, fake):
    from vecten_shared.provider.gcp import gcp_secret_name

    for name in ("AIRFLOW_FERNET_KEY", "MCP_IMPERSONATOR_PASSWORD", "SETUP_STATE_ADMIN_PASSWORD"):
        assert backend(agent, fake).describe(name) == gcp_secret_name("acme", "prod", name)


def test_a_secret_with_no_version_or_none_at_all_reads_as_unset(agent, fake):
    fake.create("MCP_SIGNING_KEY", "mcp")
    store = backend(agent, fake)
    assert store.read_secret("MCP_SIGNING_KEY") is None
    assert store.secret_has_value("MCP_PACKAGE_INDEX_URL") is False


def test_a_refused_secret_is_ungranted_and_quotes_no_detail(agent, fake):
    with pytest.raises(agent.UngrantedSecretError) as exc:
        backend(agent, fake).read_secret("HUBSPOT_API_KEY")
    assert "403 PERMISSION_DENIED" in str(exc.value) and "s3cr3t" not in str(exc.value)


def test_writing_a_secret_terraform_has_not_made_asks_for_a_deploy(agent, fake):
    store = backend(agent, fake)
    fake.host_names.add(f"{PREFIX}-mcp-MCP_GATE_DB_PASSWORD")
    with pytest.raises(agent.UngrantedSecretError):
        store.add_secret_version("MCP_GATE_DB_PASSWORD", "v")
    assert "vecten deploy --env prod" in agent._grant_advice("MCP_GATE_DB_PASSWORD", store, "prod")


def test_a_written_secret_is_waited_for_and_never_read_back_older(agent, fake):
    fake.create("MCP_STATE_DB_PASSWORD", "mcp", "old", host=True)
    store = backend(agent, fake)
    fake.stale_reads = 2
    store.add_secret_version("MCP_STATE_DB_PASSWORD", "new")
    reads = [u for m, u in fake.calls if u.endswith(":access")]
    assert len(reads) == 2 + agent.GOOGLE_VISIBLE_READS
    fake.stale_reads = 1
    assert store.read_secret("MCP_STATE_DB_PASSWORD") == "new"


def test_a_version_that_never_shows_fails_the_write(agent, fake):
    fake.create("MCP_STATE_DB_PASSWORD", "mcp", host=True)
    fake.stale_reads = 10_000
    with pytest.raises(agent.AgentError, match="does not serve the new version"):
        backend(agent, fake).add_secret_version("MCP_STATE_DB_PASSWORD", "new")


def test_tokens_are_kept_until_shortly_before_they_expire(agent, fake):
    fake.create("MCP_SIGNING_KEY", "mcp", "v")
    store = backend(agent, fake)
    store.read_secret("MCP_SIGNING_KEY")
    store.read_secret("MCP_SIGNING_KEY")
    assert fake.issued == {"host": 1, "runtime": 1}
    fake.now += 3600 - 200
    store.read_secret("MCP_SIGNING_KEY")
    assert fake.issued == {"host": 2, "runtime": 2}


@pytest.mark.parametrize("ending", [".123Z", ".123456Z", ".123456789Z", ".5Z", "+00:00"])
def test_every_documented_expiry_precision_is_read(agent, fake, ending):
    fake.expiry_format = f"%Y-%m-%dT%H:%M:%S{ending}"
    fake.create("MCP_SIGNING_KEY", "mcp", "v")
    store = backend(agent, fake)
    assert store.read_secret("MCP_SIGNING_KEY") == "v"
    assert store._tokens["runtime"][1] == fake.now + 3600


@pytest.mark.parametrize("ending", ["", ".Z", ".1234567890Z", "Zx"])
def test_an_unreadable_expiry_gives_no_token(agent, fake, ending):
    fake.expiry_format = f"%Y-%m-%dT%H:%M:%S{ending}"
    with pytest.raises(agent.AgentError, match="no token for the runtime account"):
        backend(agent, fake).read_secret("MCP_SIGNING_KEY")


def test_a_refused_token_names_the_account_and_no_detail(agent, fake):
    def refusing(method, url, headers=None, body=None):
        if url.startswith(MINT):
            return 403, b'{"error": {"status": "PERMISSION_DENIED", "message": "s3cr3t"}}'
        return fake(method, url, headers, body)

    with pytest.raises(agent.AgentError, match="runtime account .HTTP 403 PERMISSION_DENIED"):
        agent.GcpBackend(settings(), refusing).read_secret("MCP_SIGNING_KEY")


def test_bundles_and_status_are_the_hosts_and_the_rest_the_runtime_accounts(agent, fake):
    fake.objects["bundles/mcp/pointer.json"] = b"{}"
    store = backend(agent, fake)
    assert store.get_object("bundles/mcp/pointer.json") == b"{}"
    assert store.get_object("bundles/mcp/none.tar.gz") is None
    store.put_object(store.status_key("mcp", "mcp", "c 1"), b"{}")
    assert fake.objects["ship-status/mcp/c 1.json"] == b"{}"
    assert fake.issued == {"host": 1, "runtime": 0}
    store.put_object("mcp/x", b"{}")
    assert fake.issued == {"host": 1, "runtime": 1}
    with pytest.raises(agent.AgentError, match="HTTP 403"):
        store.put_object("platform/x", b"")


@pytest.mark.parametrize("changed", [{"runtime_account": ""}, {"bucket": "s3://b"}])
def test_incomplete_settings_are_refused(agent, fake, changed):
    with pytest.raises(agent.AgentError):
        backend(agent, fake, **changed)


class Chain(FakeRun):
    """FakeRun with the chain's order, top rule first."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.order = []

    def _iptables(self, args):
        result = super()._iptables(args)
        if args[3] == "-I" and result.returncode == 0:
            self.order.insert(0, tuple(args[4:]))
        return result


@pytest.mark.parametrize("network", ["", "vecten-+"])
def test_every_bridge_is_kept_off_the_metadata_address_with_dns_open(agent, network):
    run = Chain()
    host = {"cloud": "gcp", "service_network": network}
    agent.isolate_services(host, run)
    assert run.order == [*DNS, DROP]
    agent.isolate_services(host, run)
    assert run.order == [*DNS, DROP]


def test_a_drop_that_went_missing_comes_back_below_the_dns_rules(agent):
    run = Chain()
    run.rules.update(DNS)
    run.order = list(DNS)
    agent.isolate_services({"cloud": "gcp", "service_network": ""}, run)
    assert run.order[:3] == [*DNS, DROP]


def test_a_missing_dns_rule_is_put_back_above_the_drop(agent):
    run = Chain()
    run.rules.add(DROP)
    run.order = [DROP]
    agent.isolate_services({"cloud": "gcp", "service_network": ""}, run)
    assert run.order == [*DNS, DROP]


def gcp_outputs():
    out = outputs("standard")
    for key, address in (("state", "10.0.0.3"), ("warehouse", "10.0.0.4")):
        out["postgres"][key] |= {
            "host": f"{key}.example.sql-psa.goog.",
            "address": address,
            "master_secret": f"SETUP_{key.upper()}_ADMIN_PASSWORD",
        }
    out |= {"bucket": BUCKET, "secret_prefix": PREFIX, "region": "europe-west3"}
    return out


@pytest.fixture
def release(tmp_path, fake):
    out = gcp_outputs()
    for scope, names in {
        "platform": ["AIRFLOW_DB_PASSWORD", "LOADER_PASSWORD"],
        "mcp": ["MCP_STATE_DB_PASSWORD", "MCP_PROVISIONER_PASSWORD", "MCP_IMPERSONATOR_PASSWORD"],
    }.items():
        for name in names:
            fake.create(name, scope, host=True)
    for key in ("STATE", "WAREHOUSE"):
        login = json.dumps({"username": "vecten_admin", "password": f"{key}-pw"})
        fake.create(f"SETUP_{key}_ADMIN_PASSWORD", "setup", login)
    extra = {
        "cloud": "gcp",
        "project_id": PROJECT,
        "runtime_account": RUNTIME,
        "plugin_dir": "/usr/local/lib/docker/cli-plugins",
    }
    return stage(tmp_path / "releases", out, "mcp", **extra)


def ship(agent, release, run):
    return agent.ship(
        release,
        run,
        releases=release.parent,
        sleep=lambda s: None,
        resolve=lambda name: ["203.0.113.7"],
    )


def test_ship_guards_before_the_first_container_and_keeps_all_off_the_hosts_network(
    agent, release, fake
):
    run = Chain()
    ship(agent, release, run)
    runs = [c for c in run.calls if c["args"][:2] == ["docker", "run"]]
    assert compose_calls(run) and len(runs) == 3
    assert not [c for c in runs if "--network" in c["args"]]
    order = [c["args"][:2] for c in run.calls]
    enabled = order.index(["systemctl", "enable"])
    assert enabled < order.index(["docker", "run"])
    setup = {c["env"]["PGHOSTADDR"]: c["args"] for c in runs if "psql" in c["args"]}
    assert set(setup) == {"10.0.0.3", "10.0.0.4"}
    # The name the certificate carries still reaches libpq, which checks it.
    assert "state.example.sql-psa.goog." in setup["10.0.0.3"]
    assert ["-e", "PGHOSTADDR"] == setup["10.0.0.3"][
        setup["10.0.0.3"].index("PGHOSTADDR") - 1 : setup["10.0.0.3"].index("PGHOSTADDR") + 1
    ]


def test_a_host_that_cannot_be_guarded_starts_no_container(agent, release):
    run = Chain()
    run.iptables_fails = True
    with pytest.raises(agent.AgentError, match="^service isolation: "):
        ship(agent, release, run)
    assert not run.argv("docker", "run") and not compose_calls(run)


def test_a_boot_that_cannot_guard_stops_every_container(agent, release):
    ship(agent, release, Chain())
    run = Chain(containers=[("a", "mcp", "running", "Up"), ("b", "svc-x", "running", "Up")])
    run.iptables_fails = True
    with pytest.raises(agent.AgentError, match="^service isolation: "):
        agent.boot(release.parent, run, sleep=lambda s: None)
    assert run.argv("docker", "stop") == [["docker", "stop", "a", "b"]]


def test_the_stack_names_the_bucket_and_project_and_holds_no_key(agent):
    host = settings(env="prod", commit="c" * 40, airflow_parallelism=4, mcp_pool_cap=3)
    env = agent.stack_env(host)
    assert env["VECTEN_ARTIFACT_URL"] == f"{BUCKET}/platform/"
    assert env["AIRFLOW_REMOTE_BASE_LOG_FOLDER"] == f"{BUCKET}/platform/logs"
    assert env["GOOGLE_CLOUD_PROJECT"] == PROJECT
    assert not any("KEY" in name or "SECRET" in name for name in env)


def write_config(agent, **changed):
    agent.WATCH_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    agent.WATCH_CONFIG.write_text(json.dumps(settings(**changed)))


def test_the_guard_is_installed_and_applied_before_any_release(agent, tmp_path, monkeypatch):
    write_config(agent)
    monkeypatch.setattr(agent, "RELEASES", tmp_path / "releases")
    run = Chain()
    assert agent.main(["install-guard"], run=run) == 0
    assert run.order == [*DNS, DROP]
    assert agent.GUARD_AGENT.is_file()
    assert run.argv("systemctl")[-1] == ["systemctl", "enable", agent.GUARD_UNIT]
    unit = (agent.SYSTEMD_DIR / agent.GUARD_UNIT).read_text()
    assert "Condition" not in unit


def test_scaleways_settings_name_no_cloud_and_add_no_rule_before_a_release(agent, tmp_path):
    write_config(agent)
    doc = json.loads(agent.WATCH_CONFIG.read_text())
    del doc["cloud"], doc["runtime_account"]
    agent.WATCH_CONFIG.write_text(json.dumps(doc))
    run = Chain()
    agent.guard(tmp_path / "releases", run)
    assert run.calls == []


COMMIT = "ab" * 20


def test_the_watcher_ships_the_pointed_release_once_and_reports_it(agent, fake, tmp_path):
    write_config(agent)
    releases = tmp_path / "releases"

    class ShipRun:
        ships = 0

        def __call__(self, args, env=None, input=None):
            if args[0] == "tar":
                target = releases / COMMIT / agent.SHIP_DIR
                target.mkdir(parents=True)
                (target / "apply.py").write_text("# agent\n")
            if "ship" in args:
                self.ships += 1
                agent.swap(releases, releases / COMMIT)
            return subprocess.CompletedProcess(args, 0, "", "")

    run = ShipRun()
    watch = lambda: agent.watch(releases, run, http=fake, sleep=lambda s: None)  # noqa: E731
    assert watch() == "no release requested"
    pointer = {"commit": COMMIT, "requested_at": "2026-12-28T12:00:00Z"}
    fake.objects["bundles/mcp/pointer.json"] = json.dumps(pointer).encode()
    fake.objects[f"bundles/mcp/{COMMIT}.tar.gz"] = b"bundle"
    assert watch() == f"shipped {COMMIT}"
    status = json.loads(fake.objects[f"ship-status/mcp/{COMMIT}.json"])
    assert status["ok"] and status["running"] == COMMIT
    assert status["requested_at"] == pointer["requested_at"]
    assert "was handled" in watch() and run.ships == 1


def test_the_watcher_follows_a_component_that_moved_to_another_host(agent, fake, tmp_path):
    write_config(agent, components=["platform", "mcp"])
    fake.watch = settings()
    releases = tmp_path / "releases"
    pointer = {"commit": COMMIT, "requested_at": "2026-12-28T12:00:00Z"}
    fake.objects["bundles/mcp/pointer.json"] = json.dumps(pointer).encode()

    def watch():
        return agent.watch(releases, FakeRun(), http=fake, sleep=lambda s: None)

    assert "is missing" in watch()
    assert f"ship-status/mcp/{COMMIT}.json" in fake.objects
    assert agent.load_watch_config(agent.WATCH_CONFIG) == settings()


@pytest.mark.parametrize("status", [503, 404])
def test_a_pointer_waits_until_the_current_settings_can_be_read(agent, fake, tmp_path, status):
    write_config(agent)
    fake.components = ("platform", "mcp")
    fake.watch = settings(components=["platform", "mcp"])
    fake.watch_status = status
    pointer = {"commit": COMMIT, "requested_at": "2026-12-28T12:00:00Z"}
    fake.objects["bundles/mcp/pointer.json"] = json.dumps(pointer).encode()

    def watch():
        return agent.watch(tmp_path / "releases", FakeRun(), http=fake, sleep=lambda s: None)

    with pytest.raises(agent.AgentError, match=f"vecten-watch metadata entry .* HTTP {status}"):
        watch()
    assert set(fake.objects) == {"bundles/mcp/pointer.json"}
    fake.watch_status = 200
    assert "is missing" in watch()
    assert f"ship-status/mcp/{COMMIT}.json" in fake.objects


def test_unusable_watch_settings_fail_the_run_and_keep_the_file(agent, fake, tmp_path):
    write_config(agent)
    fake.watch = settings(components=[])
    with pytest.raises(agent.AgentError, match="vecten-watch metadata entry names no components"):
        agent.watch(tmp_path / "releases", FakeRun(), http=fake)
    assert agent.load_watch_config(agent.WATCH_CONFIG) == settings()


def test_the_agent_is_written_for_the_oldest_host_python():
    import ast

    from .test_vm_apply import APPLY

    ast.parse(APPLY.read_text(), feature_version=(3, 9))
