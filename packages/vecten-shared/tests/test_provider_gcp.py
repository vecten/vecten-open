import importlib.util
import sys
from pathlib import Path

import pytest

from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import LogTarget, SecretNotSet, gcp, get_provider
from vecten_shared.provider.gcp import GcpRuntimeProvider, gcp_secret_name


def _load(name: str, file: str):
    # Every package's test directory is a package named `tests`, so a relative import
    # resolves against whichever one pytest imported first; load the helper by path.
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


fixtures = _load("vecten_shared_tests_provider_fixtures", "provider_fixtures.py")
google_fakes = _load("vecten_shared_tests_google_fakes", "google_fakes.py")
PREFIX = "vecten-acme-prod-"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("VECTEN_ENVIRONMENT_FILE", raising=False)
    fixtures.write_gcp_project(tmp_path)
    return tmp_path


@pytest.fixture
def google(monkeypatch):
    return google_fakes.FakeGoogle(fixtures.GCP_PROJECT_ID).install(monkeypatch)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Time that passes only when the provider sleeps."""
    now = [0.0]
    monkeypatch.setattr(gcp.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(gcp.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    return now


def provider(root) -> GcpRuntimeProvider:
    return GcpRuntimeProvider(root, "prod")


@pytest.mark.parametrize(
    ("name", "stored"),
    [
        ("HUBSPOT_API_KEY", "vecten-acme-prod-platform-HUBSPOT_API_KEY"),
        ("MCP_PROVISIONER_PASSWORD", "vecten-acme-prod-mcp-MCP_PROVISIONER_PASSWORD"),
        ("SETUP_STATE_ADMIN_PASSWORD", "vecten-acme-prod-setup-SETUP_STATE_ADMIN_PASSWORD"),
    ],
)
def test_get_secret_reads_the_scoped_name(root, google, name, stored):
    google.secrets[stored] = [b"old", b"the-value"]
    assert provider(root).get_secret(name) == "the-value"
    assert google.calls == [
        (
            "GET",
            f"https://secretmanager.googleapis.com/v1/projects/{fixtures.GCP_PROJECT_ID}"
            f"/secrets/{stored}/versions/latest:access",
            f"Bearer {google_fakes.TOKEN}",
        )
    ]


@pytest.mark.parametrize("name", ["../MCP_X", "A" * 250])
def test_a_name_google_cannot_hold_is_refused_before_any_request(root, google, name):
    with pytest.raises(Failure) as exc:
        provider(root).get_secret(name)
    assert exc.value.code == ExitCode.USAGE and google.calls == []


def test_the_longest_name_google_holds_is_accepted():
    name = "A" * (255 - len(f"{PREFIX}platform-"))
    assert len(gcp_secret_name("acme", "prod", name)) == 255


@pytest.mark.parametrize("secrets", [{}, {f"{PREFIX}platform-HUBSPOT_API_KEY": []}])
def test_a_secret_absent_or_without_a_version_names_secret_set(root, google, secrets):
    google.secrets = secrets
    with pytest.raises(SecretNotSet) as exc:
        provider(root).get_secret("HUBSPOT_API_KEY")
    assert exc.value.code == ExitCode.PREREQUISITE
    assert "vecten secret set HUBSPOT_API_KEY --env prod" in exc.value.message


@pytest.mark.parametrize("value", [b"", b"\xff\xfe"])
def test_a_secret_without_text_is_refused(root, google, value):
    google.secrets[f"{PREFIX}platform-HUBSPOT_API_KEY"] = [value]
    with pytest.raises(Failure) as exc:
        provider(root).get_secret("HUBSPOT_API_KEY")
    assert exc.value.code == ExitCode.PREREQUISITE and "no text value" in exc.value.message
    assert not isinstance(exc.value, SecretNotSet)


def test_runtime_writes_only_the_rotated_names(root, google):
    with pytest.raises(Failure) as exc:
        provider(root).put_secret("HUBSPOT_API_KEY", "nope-value")
    assert exc.value.code == ExitCode.REFUSED and "nope-value" not in exc.value.message
    assert google.calls == []


def test_a_write_adds_a_version_and_never_creates_the_secret(root, google):
    p = provider(root)
    with pytest.raises(Failure) as exc:
        p.put_secret("MCP_SIGNING_KEY", "v1")
    assert exc.value.code == ExitCode.PREREQUISITE and "vecten deploy" in exc.value.message
    assert google.secrets == {}
    google.secrets[f"{PREFIX}mcp-MCP_SIGNING_KEY"] = []
    p.put_secret("MCP_SIGNING_KEY", "v1")
    p.put_secret("MCP_SIGNING_KEY", "zażółć")
    assert google.secrets[f"{PREFIX}mcp-MCP_SIGNING_KEY"] == [b"v1", "zażółć".encode()]
    assert p.get_secret("MCP_SIGNING_KEY") == "zażółć"


@pytest.mark.parametrize("before", [[], [b"old"]])
def test_a_write_returns_only_once_other_readers_get_it(root, google, before):
    stored = f"{PREFIX}mcp-MCP_SIGNING_KEY"
    google.secrets[stored] = list(before)
    google.lag = 5
    provider(root).put_secret("MCP_SIGNING_KEY", "new")
    assert provider(root).get_secret("MCP_SIGNING_KEY") == "new"
    reads = [url for _, url, _ in google.calls if url.endswith("/latest:access")]
    assert len(reads) == 5 + gcp.VISIBLE_READS + 1


def test_a_version_never_served_as_latest_fails_the_write(root, google, clock):
    google.secrets[f"{PREFIX}mcp-MCP_SIGNING_KEY"] = [b"old"]
    google.lag = 10**6
    p = provider(root)
    with pytest.raises(Failure) as exc:
        p.put_secret("MCP_SIGNING_KEY", "n3w")
    assert exc.value.code == ExitCode.TOOL_FAILED and "n3w" not in exc.value.message
    assert clock[0] == gcp.VISIBLE_TIMEOUT_SECONDS
    # The process that wrote it reads its own version by number.
    assert p.get_secret("MCP_SIGNING_KEY") == "n3w"


@pytest.mark.parametrize("reads", range(gcp.VISIBLE_READS))
@pytest.mark.parametrize("lag", [0, 2])
def test_a_write_another_process_overtakes_fails(root, google, clock, reads, lag):
    google.secrets[f"{PREFIX}mcp-MCP_SIGNING_KEY"] = [b"old"]
    google.lag = lag
    google.overtake = (reads, b"th3irs")
    p = provider(root)
    with pytest.raises(Failure) as exc:
        p.put_secret("MCP_SIGNING_KEY", "0urs")
    assert exc.value.code == ExitCode.TOOL_FAILED and "another process" in exc.value.message
    assert "0urs" not in exc.value.message and "th3irs" not in exc.value.message
    assert clock[0] < gcp.VISIBLE_TIMEOUT_SECONDS
    # An ordinary read still takes the newest version, whoever wrote it.
    assert p.get_secret("MCP_SIGNING_KEY") == "th3irs"


def test_a_version_another_process_wrote_later_wins(root, google):
    google.secrets[f"{PREFIX}mcp-MCP_SIGNING_KEY"] = []
    p = provider(root)
    p.put_secret("MCP_SIGNING_KEY", "ours")
    provider(root).put_secret("MCP_SIGNING_KEY", "theirs")
    assert p.get_secret("MCP_SIGNING_KEY") == "theirs"


def test_the_listing_reads_every_page_and_only_this_environments_set_names(root, google):
    google.secrets = {
        f"{PREFIX}platform-HUBSPOT_API_KEY": [b"a"],
        f"{PREFIX}platform-MCP_ALERT_TOKEN": [b"another scope's name"],
        f"{PREFIX}mcp-MCP_ALERT_TOKEN": [b"b"],
        f"{PREFIX}mcp-MCP_SIGNING_KEY": [],
        f"{PREFIX}platform-DISABLED": [b"c"],
        f"{PREFIX}nosuch-NAME": [b"d"],
        f"{PREFIX}platform-1BAD": [b"no vecten name"],
        f"{PREFIX}platform-platform-KEY": [b"KEY of an environment named prod-platform"],
        f"{PREFIX}eu-platform-OF_PROD_EU": [b"e"],
        "vecten-other-prod-platform-X": [b"f"],
        "someone-elses": [b"g"],
    }
    google.disabled = {f"{PREFIX}platform-DISABLED"}
    assert provider(root).list_secrets() == ["HUBSPOT_API_KEY", "MCP_ALERT_TOKEN"]
    read = {url.rsplit("/secrets/", 1)[1] for _, url, _ in google.calls if "/versions/" in url}
    assert read == {
        f"{PREFIX}{name}/versions/latest"
        for name in (
            "platform-HUBSPOT_API_KEY",
            "platform-DISABLED",
            "mcp-MCP_ALERT_TOKEN",
            "mcp-MCP_SIGNING_KEY",
        )
    }


@pytest.mark.parametrize("operation", ["get_secret", "list_secrets", "put_secret"])
def test_an_error_names_the_status_only(root, google, operation):
    google.fail = (403, "PERMISSION_DENIED", "caller may not use s3cr3t")
    args = {
        "get_secret": ("HUBSPOT_API_KEY",),
        "list_secrets": (),
        "put_secret": ("MCP_SIGNING_KEY", "s3cr3t"),
    }[operation]
    with pytest.raises(Failure) as exc:
        getattr(provider(root), operation)(*args)
    assert exc.value.code == ExitCode.TOOL_FAILED
    assert exc.value.message.startswith("Secret Manager ")
    assert exc.value.message.endswith(" failed: HTTP 403 PERMISSION_DENIED")


def test_a_failed_sign_in_names_its_type_only(root, google, monkeypatch):
    from google.auth.exceptions import RefreshError

    def refuse(*args, **kwargs):
        raise RefreshError("no identity; s3cr3t")

    monkeypatch.setattr(google.credentials, "before_request", refuse)
    with pytest.raises(Failure) as exc:
        provider(root).get_secret("HUBSPOT_API_KEY")
    assert exc.value.code == ExitCode.TOOL_FAILED
    assert exc.value.message.endswith("failed: RefreshError")


def test_the_recorded_project_wins_over_the_shells(root, google, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "someone-elses")
    google.secrets[f"{PREFIX}platform-HUBSPOT_API_KEY"] = [b"v"]
    assert provider(root).get_secret("HUBSPOT_API_KEY") == "v"


def test_without_a_recorded_project_the_variable_names_it(root, google, monkeypatch):
    fixtures.write_gcp_project(root, project_id=None)
    google.secrets[f"{PREFIX}platform-HUBSPOT_API_KEY"] = [b"v"]
    with pytest.raises(Failure) as exc:
        provider(root).get_secret("HUBSPOT_API_KEY")
    assert exc.value.code == ExitCode.CONFIG and "vecten bootstrap" in exc.value.message
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", fixtures.GCP_PROJECT_ID)
    assert provider(root).get_secret("HUBSPOT_API_KEY") == "v"


def test_log_target_is_the_platform_logs_prefix(root):
    assert provider(root).log_target("prod") == LogTarget(
        "bucket", f"{fixtures.GCP_BUCKET}/platform/logs"
    )


@pytest.mark.parametrize(
    ("operation", "args"),
    [
        ("bootstrap", ("prod", "acme/data")),
        ("provision", ("prod",)),
        ("destroy", ("prod",)),
        ("ship", ("prod", "platform", "/tmp/project")),
    ],
)
def test_control_plane_operations_are_refused_at_runtime(root, operation, args):
    with pytest.raises(Failure) as exc:
        getattr(provider(root), operation)(*args)
    assert exc.value.code == ExitCode.REFUSED
    assert operation in exc.value.message and "vecten CLI" in exc.value.message


def test_get_provider_returns_the_gcp_runtime_class(root):
    p = get_provider("gcp", root, "prod")
    assert isinstance(p, GcpRuntimeProvider) and p.env == "prod"
