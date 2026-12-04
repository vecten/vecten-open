import json
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from .test_vm_apply import load_agent

CLIENT_ID = "00000000-0000-0000-0000-0000000000c1"
VAULTS = "kvexample0001"
BUCKET = "az://stexample0001/env"
BLOB_ROOT = "https://stexample0001.blob.core.windows.net/env/"
IMDS = "http://169.254.169.254/metadata/identity/oauth2/token"
BACKUPS_ROOT = "https://stbackups0001.blob.core.windows.net/backups/"
SAS = "sv=2023-11-03&sr=d&sp=cw&sig=SIGNATURE"
SHIP_DIR = Path("/opt/vecten/releases/test/.vecten/ship")
DUMP_URL = f"{BACKUPS_ROOT}acme/prod/20261130T120000Z/?{SAS}"


class FakeAzure:
    """Instance metadata, Key Vault and Blob, as `http(method, url, headers, body)` sees them."""

    def __init__(self, now=1_000_000.0):
        self.now = now
        self.calls = []
        # vault -> {stored name: (value, content type)}
        self.vaults = {f"{VAULTS}-{s}": {} for s in ("platform", "mcp", "setup")}
        self.blobs = {}
        self.denied = set()
        self.blocks = {}
        self.backups = {}
        self.block_counts = {}
        self.tokens_issued = 0

    def __call__(self, method, url, headers=None, body=None, privileged=False):
        headers = headers or {}
        self.calls.append({"method": method, "url": url, "headers": dict(headers)})
        parts = urlsplit(url)
        if url.startswith(IMDS):
            assert headers.get("Metadata") == "true" and method == "GET"
            query = {k: v[0] for k, v in parse_qs(parts.query).items()}
            assert query["client_id"] == CLIENT_ID
            self.tokens_issued += 1
            doc = {
                "access_token": f"token-{query['resource']}-{self.tokens_issued}",
                "expires_on": str(int(self.now) + 3600),
            }
            return 200, json.dumps(doc).encode()
        if parts.hostname.endswith(".vault.azure.net"):
            assert headers["Authorization"].startswith("Bearer token-https://vault.azure.net")
            return self._vault(method, parts.hostname.split(".")[0], parts, body)
        if url.startswith(BACKUPS_ROOT):
            assert "Authorization" not in headers and SAS in url
            return self._backup(method, url, headers, body)
        if url.startswith(BLOB_ROOT):
            assert headers["Authorization"].startswith("Bearer token-https://storage.azure.com/")
            assert headers["x-ms-version"] == "2023-11-03"
            return self._blob(method, unquote(url[len(BLOB_ROOT) :].split("?")[0]), headers, body)
        raise AssertionError(f"unexpected request {method} {url}")

    def _vault(self, method, vault, parts, body):
        name = unquote(parts.path.split("/secrets/", 1)[1].split("/")[0])
        assert "api-version=7.4" in parts.query
        if (vault, name) in self.denied:
            return 403, b'{"error": {"code": "Forbidden", "message": "caller s3cr3t-detail"}}'
        secrets = self.vaults[vault]
        if method == "GET":
            if name not in secrets:
                return 404, b'{"error": {"code": "SecretNotFound"}}'
            value, kind = secrets[name]
            doc = {"value": value, "id": f"https://{vault}.vault.azure.net/secrets/{name}/1"}
            if kind:
                doc["contentType"] = kind
            return 200, json.dumps(doc).encode()
        if method == "PUT":
            secrets[name] = (json.loads(body)["value"], None)
            return 200, b"{}"
        raise AssertionError(f"unexpected Key Vault call {method}")

    def _backup(self, method, url, headers, body):
        assert method == "PUT" and headers["x-ms-version"] == "2023-11-03"
        parts = urlsplit(url)
        name = unquote(parts.path[len(urlsplit(BACKUPS_ROOT).path) :])
        query = parse_qs(parts.query)
        if query.get("comp") == ["block"]:
            self.blocks.setdefault(name, {})[query["blockid"][0]] = body
            return 201, b""
        if query.get("comp") == ["blocklist"]:
            ids = [
                line.split("<Latest>")[1].split("</Latest>")[0]
                for line in body.decode().split("\n")
                if "<Latest>" in line
            ]
            staged = self.blocks.pop(name, {})
            self.backups[name] = b"".join(staged[i] for i in ids)
            self.block_counts[name] = len(ids)
            return 201, b""
        raise AssertionError(f"unexpected backup call {url}")

    def _blob(self, method, key, headers, body):
        if method == "GET":
            if key not in self.blobs:
                return 404, b"<Error><Code>BlobNotFound</Code></Error>"
            return 200, self.blobs[key]
        if method == "PUT":
            assert headers["x-ms-blob-type"] == "BlockBlob"
            self.blobs[key] = body
            return 201, b""
        raise AssertionError(f"unexpected Blob call {method}")


@pytest.fixture
def agent():
    return load_agent()


@pytest.fixture
def fake(agent, monkeypatch):
    fake = FakeAzure()
    monkeypatch.setattr(agent.time, "time", lambda: fake.now)
    return fake


def backend(agent, fake):
    return agent.AzureBackend(VAULTS, BUCKET, CLIENT_ID, http=fake)


@pytest.mark.parametrize(
    ("name", "vault", "stored"),
    [
        ("AIRFLOW_DB_PASSWORD", f"{VAULTS}-platform", "AIRFLOW-DB-PASSWORD"),
        ("MCP_STATE_DB_PASSWORD", f"{VAULTS}-mcp", "MCP-STATE-DB-PASSWORD"),
        ("SETUP_STATE_ADMIN_PASSWORD", f"{VAULTS}-setup", "SETUP-STATE-ADMIN-PASSWORD"),
    ],
)
def test_a_secret_is_read_from_its_scope_vault(agent, fake, name, vault, stored):
    fake.vaults[vault][stored] = ("v1", None)
    store = backend(agent, fake)
    assert store.read_secret(name) == "v1"
    assert store.describe(name) == f"{vault}/{stored}"


def test_the_names_map_as_the_runtime_provider_maps_them(agent):
    from vecten_shared.provider.azure import azure_secret_name

    for name in ("AIRFLOW_FERNET_KEY", "MCP_IMPERSONATOR_PASSWORD", "LOADER_PASSWORD"):
        assert agent.azure_secret_name(name) == azure_secret_name(name)


def test_a_missing_secret_and_a_placeholder_read_as_unset(agent, fake):
    fake.vaults[f"{VAULTS}-platform"]["AIRFLOW-DB-PASSWORD"] = ("unset", "vecten/unset")
    store = backend(agent, fake)
    assert store.read_secret("AIRFLOW_DB_PASSWORD") is None
    assert store.read_secret("LOADER_PASSWORD") is None
    assert store.secret_has_value("AIRFLOW_DB_PASSWORD") is False


def test_a_new_version_replaces_the_placeholder(agent, fake):
    fake.vaults[f"{VAULTS}-mcp"]["MCP-SIGNING-KEY"] = ("unset", "vecten/unset")
    store = backend(agent, fake)
    store.add_secret_version("MCP_SIGNING_KEY", "generated")
    assert fake.vaults[f"{VAULTS}-mcp"]["MCP-SIGNING-KEY"] == ("generated", None)
    assert store.read_secret("MCP_SIGNING_KEY") == "generated"


def test_a_refused_secret_is_ungranted_and_names_no_detail(agent, fake):
    fake.denied.add((f"{VAULTS}-platform", "AIRFLOW-JWT-SECRET"))
    store = backend(agent, fake)
    with pytest.raises(agent.UngrantedSecretError) as exc:
        store.read_secret("AIRFLOW_JWT_SECRET")
    assert "403" in str(exc.value) and "Forbidden" in str(exc.value)
    assert "s3cr3t" not in str(exc.value)


def test_the_master_secret_reference_is_its_logical_name(agent, fake):
    fake.vaults[f"{VAULTS}-setup"]["SETUP-STATE-ADMIN-PASSWORD"] = ('{"username": "u"}', None)
    assert backend(agent, fake).read_reference("SETUP_STATE_ADMIN_PASSWORD") == '{"username": "u"}'


def test_tokens_are_cached_until_shortly_before_they_expire(agent, fake):
    fake.vaults[f"{VAULTS}-platform"]["X"] = ("1", None)
    store = backend(agent, fake)
    store.read_secret("X")
    store.read_secret("X")
    assert fake.tokens_issued == 1
    fake.now += 3600 - 200
    store.read_secret("X")
    assert fake.tokens_issued == 2


def test_objects_round_trip_and_a_missing_one_reads_none(agent, fake):
    store = backend(agent, fake)
    assert store.get_object("platform/dbt/built_commit") is None
    store.put_object("mcp/runs/x.out", b"line\n")
    assert fake.blobs == {"mcp/runs/x.out": b"line\n"}
    assert store.get_object("mcp/runs/x.out") == b"line\n"


def test_backend_for_an_azure_host_takes_its_identity(agent, fake):
    host = {
        "cloud": "azure",
        "region": "polandcentral",
        "secret_prefix": VAULTS,
        "bucket": BUCKET,
        "client_id": CLIENT_ID,
    }
    store = agent.backend_for(host, run=None, http=fake)
    assert isinstance(store, agent.AzureBackend)
    with pytest.raises(agent.AgentError) as exc:
        agent.backend_for({k: v for k, v in host.items() if k != "client_id"}, run=None, http=fake)
    assert "client_id" in str(exc.value)


BRIDGE = "vecten-+"


def test_services_are_kept_off_instance_metadata_and_the_azure_host_endpoint(agent):
    from .test_vm_apply import FakeRun

    run = FakeRun()
    agent.isolate_services({"cloud": "azure", "service_network": BRIDGE}, run)
    # The host endpoint is also Azure's DNS resolver, so only its agent ports are dropped.
    assert run.rules == {
        ("DOCKER-USER", "-i", BRIDGE, "-d", "169.254.169.254", "-j", "DROP"),
        (
            "DOCKER-USER",
            "-i",
            BRIDGE,
            "-d",
            "168.63.129.16",
            "-p",
            "tcp",
            "-m",
            "multiport",
            "--dports",
            "80,32526",
            "-j",
            "DROP",
        ),
    }


def test_the_azure_stack_signs_with_the_host_identity_and_logs_to_blob(agent):
    host = {
        "cloud": "azure",
        "env": "prod",
        "region": "polandcentral",
        "bucket": BUCKET,
        "client_id": CLIENT_ID,
        "commit": "c" * 40,
        "airflow_parallelism": 4,
        "mcp_pool_cap": 3,
    }
    env = agent.stack_env(host)
    assert env["VECTEN_PROVIDER"] == "azure"
    assert env["VECTEN_ARTIFACT_URL"] == f"{BUCKET}/platform/"
    assert env["AIRFLOW_REMOTE_BASE_LOG_FOLDER"] == "wasb://platform/logs"
    assert env["AIRFLOW_REMOTE_LOG_CONTAINER"] == "env"
    assert env["AZURE_CLIENT_ID"] == CLIENT_ID
    assert json.loads(env["AIRFLOW_CONN_WASB_DEFAULT"]) == {
        "conn_type": "wasb",
        "host": "https://stexample0001.blob.core.windows.net",
        "extra": {"managed_identity_client_id": CLIENT_ID},
    }
    assert not any(k.startswith(("SCW_", "AWS_ACCESS", "AWS_SECRET")) for k in env)


def test_azure_plugins_go_where_ubuntus_docker_reads_them(agent):
    assert agent.PLUGIN_DIRS["azure"] == agent.PLUGIN_DIRS["scaleway"]


FAKE_DOCKER = """#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
with open("LOG_PATH", "a") as log:
    password = "set" if os.environ.get("PGPASSWORD") else "unset"
    seen = sorted(k for k in os.environ if k.startswith("VECTEN"))
    user = os.environ.get("PGUSER", "")
    tls = os.environ["PGSSLMODE"] + " " + os.environ["PGSSLROOTCERT"]
    fields = [" ".join(args), tls, "user=" + user, "password=" + password]
    log.write(" ".join(fields) + " vecten_env=" + ",".join(seen) + "\\n")
db = args[args.index("-d") + 1] if "-d" in args else "roles-" + args[args.index("-h") + 1][:20]
if db == "broken" or (db.startswith("roles-") and "broken" in db):
    sys.stderr.write("pg_dump: error: connection to server failed\\n")
    sys.exit(3)
sys.stdout.buffer.write(("dump-of-" + db + ";").encode() * 10)
"""

DUMP_OUTPUTS = {
    "postgres": {
        "state": {
            "host": "vecten-acme-prod-state-abcdef.postgres.database.azure.com",
            "port": 5432,
            "databases": ["airflow", "mcp_state"],
            "master_secret": "SETUP_STATE_ADMIN_PASSWORD",
        },
        "warehouse": {
            "host": "vecten-acme-prod-warehouse-abcdef.postgres.database.azure.com",
            "port": 5432,
            "databases": ["warehouse"],
            "master_secret": "SETUP_WAREHOUSE_ADMIN_PASSWORD",
        },
    }
}
STAMP = "acme/prod/20261130T120000Z/"


def dump_urls(*names):
    names = names or ("state-airflow.dump", "state-mcp_state.dump", "warehouse-warehouse.dump")
    return {n: f"{BACKUPS_ROOT}{STAMP}{n}?{SAS}" for n in names}


@pytest.fixture
def pg_dump(agent, tmp_path, monkeypatch):
    script = tmp_path / "docker"
    log = tmp_path / "pg_dump.log"
    script.write_text(FAKE_DOCKER.replace("LOG_PATH", str(log)))
    script.chmod(0o755)
    monkeypatch.setattr(agent, "DOCKER", str(script))
    monkeypatch.setenv("VECTEN_DUMP_URLS", "must-not-reach-the-child")
    monkeypatch.setattr(agent, "DUMP_BLOCK_BYTES", 64)
    monkeypatch.setattr(agent, "RETRY_SECONDS", 0)
    return log


@pytest.fixture
def masters(fake):
    for key in ("STATE", "WAREHOUSE"):
        fake.vaults[f"{VAULTS}-setup"][f"SETUP-{key}-ADMIN-PASSWORD"] = (
            json.dumps({"username": "vecten_admin", "password": f"{key.lower()}-pw"}),
            None,
        )


def dump(agent, fake, urls=None, outputs=None):
    return agent.dump(
        outputs or DUMP_OUTPUTS, urls or dump_urls(), backend(agent, fake), "postgres:17", SHIP_DIR
    )


def test_each_database_streams_in_blocks_and_commits_a_block_list(agent, fake, pg_dump, masters):
    lines = dump(agent, fake)
    assert fake.backups == {
        f"{STAMP}state-airflow.dump": b"dump-of-airflow;" * 10,
        f"{STAMP}state-mcp_state.dump": b"dump-of-mcp_state;" * 10,
        f"{STAMP}warehouse-warehouse.dump": b"dump-of-warehouse;" * 10,
    }
    assert fake.block_counts[f"{STAMP}state-airflow.dump"] == 3
    assert lines == [
        f"backups/{STAMP}state-airflow.dump 160",
        f"backups/{STAMP}state-mcp_state.dump 180",
        f"backups/{STAMP}warehouse-warehouse.dump 180",
    ]


def test_pg_dump_runs_from_the_pinned_image_with_the_credential_in_its_environment(
    agent, fake, pg_dump, masters
):
    dump(agent, fake)
    first = pg_dump.read_text().splitlines()[0]
    assert first.startswith(
        f"run --rm --network host -v {SHIP_DIR}:/sql:ro -e PGUSER -e PGPASSWORD -e PGSSLMODE "
        "-e PGSSLROOTCERT postgres:17 pg_dump -Fc "
        "-h vecten-acme-prod-state-abcdef.postgres.database.azure.com -p 5432 -d airflow"
    )
    assert "user=vecten_admin password=set vecten_env=" in first
    assert "verify-full /sql/postgres-ca/state.pem" in first
    assert "verify-full /sql/postgres-ca/warehouse.pem" in pg_dump.read_text().splitlines()[-1]
    assert first.endswith("vecten_env=")
    assert "state-pw" not in pg_dump.read_text()


def test_only_the_databases_the_urls_name_are_dumped(agent, fake, pg_dump, masters):
    lines = dump(agent, fake, dump_urls("state-airflow.dump", "state-mcp_state.dump"))
    assert sorted(fake.backups) == [f"{STAMP}state-airflow.dump", f"{STAMP}state-mcp_state.dump"]
    assert len(lines) == 2


def test_a_url_for_a_database_the_outputs_lack_is_refused(agent, fake, pg_dump, masters):
    with pytest.raises(agent.AgentError) as exc:
        dump(agent, fake, dump_urls("state-airflow.dump", "elsewhere-x.dump"))
    assert "elsewhere-x.dump" in str(exc.value) and fake.backups == {}


def test_nothing_to_dump_is_refused(agent, fake, pg_dump, masters):
    with pytest.raises(agent.AgentError) as exc:
        agent.dump(DUMP_OUTPUTS, {}, backend(agent, fake), "postgres:17", SHIP_DIR)
    assert "VECTEN_DUMP_URLS" in str(exc.value)


def test_a_failing_dump_names_instance_and_database_and_never_the_sas(
    agent, fake, pg_dump, masters
):
    outputs = json.loads(json.dumps(DUMP_OUTPUTS))
    outputs["postgres"]["warehouse"]["databases"] = ["broken"]
    with pytest.raises(agent.AgentError) as exc:
        dump(
            agent,
            fake,
            {**dump_urls("state-airflow.dump"), **dump_urls("warehouse-broken.dump")},
            outputs,
        )
    assert (
        "warehouse" in str(exc.value) and "broken" in str(exc.value) and "exit 3" in str(exc.value)
    )
    assert "SIGNATURE" not in str(exc.value) and "sig=" not in str(exc.value)


def test_each_instances_roles_go_to_a_blob_of_their_own(agent, fake, pg_dump, masters):
    # pg_dump carries no roles, and the grants a dump holds name the people's roles.
    lines = dump(agent, fake, dump_urls("state-airflow.dump", "state-roles.sql"))
    assert fake.backups[f"{STAMP}state-roles.sql"] == b"dump-of-roles-vecten-acme-prod-sta;" * 10
    assert f"backups/{STAMP}state-roles.sql 350" in lines
    [roles] = [ln for ln in pg_dump.read_text().splitlines() if "pg_dumpall" in ln]
    assert roles.startswith(
        f"run --rm --network host -v {SHIP_DIR}:/sql:ro -e PGUSER -e PGPASSWORD -e PGSSLMODE "
        "-e PGSSLROOTCERT postgres:17 pg_dumpall "
        "--roles-only --no-role-passwords "
        "-h vecten-acme-prod-state-abcdef.postgres.database.azure.com -p 5432 -l postgres"
    )
    assert "verify-full /sql/postgres-ca/state.pem" in roles
    assert "user=vecten_admin password=set vecten_env=" in roles


def test_a_failing_roles_dump_names_the_instance(agent, fake, pg_dump, masters):
    outputs = json.loads(json.dumps(DUMP_OUTPUTS))
    outputs["postgres"]["warehouse"]["host"] = "broken.postgres.database.azure.com"
    with pytest.raises(agent.AgentError) as exc:
        dump(agent, fake, dump_urls("warehouse-roles.sql"), outputs)
    assert str(exc.value) == "pg_dumpall of the roles on the warehouse instance failed (exit 3)"


def test_a_url_without_a_sas_is_refused(agent, fake, pg_dump, masters):
    urls = {"state-airflow.dump": f"{BACKUPS_ROOT}{STAMP}state-airflow.dump"}
    with pytest.raises(agent.AgentError) as exc:
        dump(agent, fake, urls)
    assert "SAS" in str(exc.value)
    assert fake.backups == {}


def test_a_refused_block_names_the_blob_and_never_the_sas(
    agent, fake, pg_dump, masters, monkeypatch
):
    monkeypatch.setattr(
        fake, "_backup", lambda *args: (403, b"<Error><Code>AuthorizationFailure</Code></Error>")
    )
    with pytest.raises(agent.AgentError) as exc:
        dump(agent, fake)
    assert "state-airflow.dump" in str(exc.value) and "403" in str(exc.value)
    assert "SIGNATURE" not in str(exc.value)


def test_a_passing_server_error_on_a_block_is_retried(agent, fake, pg_dump, masters, monkeypatch):
    original = fake._backup
    failures = {"left": 2}

    def flaky(method, url, headers, body):
        if failures["left"] and "comp=block&" in url:
            failures["left"] -= 1
            return 503, b""
        return original(method, url, headers, body)

    monkeypatch.setattr(fake, "_backup", flaky)
    dump(agent, fake)
    assert fake.backups[f"{STAMP}state-airflow.dump"] == b"dump-of-airflow;" * 10


def test_dump_current_reads_the_urls_from_the_environment(agent, monkeypatch):
    monkeypatch.setenv("VECTEN_DUMP_URLS", "not json")
    with pytest.raises(agent.AgentError) as exc:
        agent.dump_urls_from_environment()
    assert "VECTEN_DUMP_URLS" in str(exc.value) and "not json" not in str(exc.value)
    monkeypatch.setenv("VECTEN_DUMP_URLS", json.dumps(dump_urls()))
    assert agent.dump_urls_from_environment() == dump_urls()


def test_an_azure_stack_without_the_host_identity_refuses(agent):
    host = {
        "cloud": "azure",
        "env": "prod",
        "region": "polandcentral",
        "bucket": BUCKET,
        "commit": "c" * 40,
        "airflow_parallelism": 4,
        "mcp_pool_cap": 3,
    }
    with pytest.raises(agent.AgentError) as exc:
        agent.stack_env(host)
    assert "client_id" in str(exc.value)


def test_client_id_is_an_optional_host_key(agent):
    assert agent.OPTIONAL_HOST_KEYS["client_id"] == ""
