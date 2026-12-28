import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import SCOPES, LogTarget, SecretNotSet, get_provider
from vecten_shared.provider.azure import (
    AzureRuntimeProvider,
    azure_secret_name,
    azure_vault_url,
    vecten_secret_name,
)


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
azure_fakes = _load("vecten_shared_tests_azure_fakes", "azure_fakes.py")
PREFIX = fixtures.AZURE_VAULT_PREFIX


@pytest.fixture
def root(tmp_path):
    fixtures.write_azure_project(tmp_path)
    return tmp_path


@pytest.fixture
def azure(monkeypatch):
    fake = azure_fakes.FakeAzure().install(monkeypatch)
    for scope in SCOPES:
        fake.vaults[f"{PREFIX}-{scope}"] = {}
    return fake


def provider(root) -> AzureRuntimeProvider:
    return AzureRuntimeProvider(root, "prod")


@pytest.mark.parametrize(
    ("name", "stored"),
    [
        ("HUBSPOT_API_KEY", "HUBSPOT-API-KEY"),
        ("MCP_IMPERSONATOR_PASSWORD", "MCP-IMPERSONATOR-PASSWORD"),
        ("SETUP_WAREHOUSE_ADMIN_PASSWORD", "SETUP-WAREHOUSE-ADMIN-PASSWORD"),
        ("_LEADING", "-LEADING"),
        ("A__B", "A--B"),
        ("X1", "X1"),
    ],
)
def test_secret_names_round_trip(name, stored):
    assert azure_secret_name(name) == stored
    assert vecten_secret_name(stored) == name


@pytest.mark.parametrize("stored", ["hubspot-api-key", "Hubspot-Key", "1ABC", "A.B", ""])
def test_a_stored_name_vecten_would_not_write_maps_to_nothing(stored):
    assert vecten_secret_name(stored) is None


@pytest.mark.parametrize("name", ["hubspot_key", "Hubspot_KEY", "A" * 128])
def test_a_lower_case_or_long_name_is_refused_before_any_request(root, azure, name):
    with pytest.raises(Failure) as exc:
        provider(root).get_secret(name)
    assert exc.value.code == ExitCode.USAGE
    assert "upper-case" in exc.value.message
    assert azure.calls == []


def test_the_vault_url_joins_prefix_and_scope():
    assert azure_vault_url(PREFIX, "mcp") == f"https://{PREFIX}-mcp.vault.azure.net"


@pytest.mark.parametrize(
    ("name", "scope", "stored"),
    [
        ("HUBSPOT_API_KEY", "platform", "HUBSPOT-API-KEY"),
        ("MCP_PROVISIONER_PASSWORD", "mcp", "MCP-PROVISIONER-PASSWORD"),
        ("SETUP_STATE_ADMIN_PASSWORD", "setup", "SETUP-STATE-ADMIN-PASSWORD"),
    ],
)
def test_get_secret_reads_the_scope_vault(root, azure, name, scope, stored):
    azure.vaults[f"{PREFIX}-{scope}"][stored] = ["the-value"]
    assert provider(root).get_secret(name) == "the-value"
    urls = {url for method, url, auth in azure.calls if auth}
    assert urls == {f"https://{PREFIX}-{scope}.vault.azure.net/secrets/{stored}/"} or urls == {
        f"https://{PREFIX}-{scope}.vault.azure.net/secrets/{stored}"
    }
    assert azure.credential.scopes == ["https://vault.azure.net/.default"]


def test_missing_secret_names_secret_set_for_the_environment(root, azure):
    with pytest.raises(SecretNotSet) as exc:
        provider(root).get_secret("HUBSPOT_API_KEY")
    assert exc.value.code == ExitCode.PREREQUISITE
    assert "vecten secret set HUBSPOT_API_KEY --env prod" in exc.value.message


def test_runtime_writes_only_the_rotated_names(root, azure):
    with pytest.raises(Failure) as exc:
        provider(root).put_secret("HUBSPOT_API_KEY", "nope-value")
    assert exc.value.code == ExitCode.REFUSED
    assert "vecten CLI" in exc.value.message and "nope-value" not in exc.value.message
    assert azure.calls == []


def test_a_terraform_placeholder_reads_as_not_set_until_a_vm_writes_it(root, azure):
    # Terraform creates each secret a VM writes, with this content type and a stand-in value,
    # so the VM's role on it can exist before the VM generates the value.
    azure.vaults[f"{PREFIX}-mcp"]["MCP-SIGNING-KEY"] = ["unset"]
    azure.content_types[(f"{PREFIX}-mcp", "MCP-SIGNING-KEY")] = "vecten/unset"
    p = provider(root)
    with pytest.raises(SecretNotSet) as exc:
        p.get_secret("MCP_SIGNING_KEY")
    assert exc.value.code == ExitCode.PREREQUISITE and "not set" in exc.value.message
    assert "MCP_SIGNING_KEY" not in p.list_secrets()
    p.put_secret("MCP_SIGNING_KEY", '{"private": "k"}')
    assert p.get_secret("MCP_SIGNING_KEY") == '{"private": "k"}'
    assert "MCP_SIGNING_KEY" in p.list_secrets()


def test_impersonator_password_is_written_to_the_mcp_vault(root, azure):
    p = provider(root)
    p.put_secret("MCP_IMPERSONATOR_PASSWORD", "v1")
    p.put_secret("MCP_IMPERSONATOR_PASSWORD", "v2")
    assert azure.vaults[f"{PREFIX}-mcp"]["MCP-IMPERSONATOR-PASSWORD"] == ["v1", "v2"]
    assert p.get_secret("MCP_IMPERSONATOR_PASSWORD") == "v2"


def test_a_vms_listing_covers_the_vaults_its_identity_reads(root, azure):
    # A platform VM holds a role on the platform vault only; every other vault refuses it.
    azure.vaults[f"{PREFIX}-platform"]["HUBSPOT-API-KEY"] = ["a"]
    azure.vaults[f"{PREFIX}-mcp"]["MCP-ALERT-TOKEN"] = ["b"]
    azure.forbidden = {f"{PREFIX}-{scope}" for scope in SCOPES if scope != "platform"}
    assert provider(root).list_secrets() == ["HUBSPOT_API_KEY"]


def test_a_listing_failure_other_than_a_refusal_is_reported(root, azure):
    azure.fail = (500, "InternalServerError", "boom")
    with pytest.raises(Failure) as exc:
        provider(root).list_secrets()
    assert exc.value.code == ExitCode.TOOL_FAILED and "GetSecrets" in exc.value.message


def test_list_secrets_reads_every_page_and_skips_foreign_names(root, azure):
    azure.vaults[f"{PREFIX}-platform"].update(
        {
            "HUBSPOT-API-KEY": ["a"],
            "hubspot-api-key": ["b"],
            "MCP-ALERT-TOKEN": ["c"],
            "FOO.BAR": ["d"],
            "LOADER-PASSWORD": ["e"],
        }
    )
    azure.vaults[f"{PREFIX}-mcp"]["MCP-ALERT-TOKEN"] = ["f"]
    assert provider(root).list_secrets() == [
        "HUBSPOT_API_KEY",
        "LOADER_PASSWORD",
        "MCP_ALERT_TOKEN",
    ]
    pages = [url for method, url, auth in azure.calls if auth and url.endswith("/secrets")]
    assert len([url for url in pages if f"{PREFIX}-platform." in url]) == 3


def test_an_error_names_the_type_and_code_only(root, azure):
    azure.fail = (403, "Forbidden", "caller may not read the-secret-value")
    with pytest.raises(Failure) as exc:
        provider(root).get_secret("HUBSPOT_API_KEY")
    assert exc.value.code == ExitCode.TOOL_FAILED
    assert exc.value.message.startswith("Key Vault GetSecret failed: ")
    assert "Forbidden" in exc.value.message
    assert "the-secret-value" not in exc.value.message


def test_a_failed_sign_in_is_a_tool_failure(root, azure, monkeypatch):
    from azure.core.exceptions import ClientAuthenticationError

    class Refusing:
        def get_token(self, *scopes, **kwargs):
            raise ClientAuthenticationError("no identity; secret s3cr3t")

    monkeypatch.setattr(azure.credential, "get_token", Refusing().get_token)
    with pytest.raises(Failure) as exc:
        provider(root).get_secret("HUBSPOT_API_KEY")
    assert exc.value.code == ExitCode.TOOL_FAILED
    assert "ClientAuthenticationError" in exc.value.message
    assert "s3cr3t" not in exc.value.message


def test_log_target_is_the_platform_logs_prefix(root):
    assert provider(root).log_target("prod") == LogTarget(
        "bucket", f"{fixtures.AZURE_BUCKET}/platform/logs"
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


def test_get_provider_returns_the_azure_runtime_class(root):
    p = get_provider("azure", root, "prod")
    assert isinstance(p, AzureRuntimeProvider) and p.env == "prod"


def test_constructing_the_provider_reads_nothing(tmp_path, azure):
    p = AzureRuntimeProvider(tmp_path / "absent", "prod")
    assert p.env == "prod" and azure.calls == []


def test_importing_the_runtime_seams_loads_no_azure_sdk():
    code = (
        "import sys, vecten_shared.provider, vecten_shared.provider.azure, "
        "vecten_shared.storage, vecten_shared.azure_clients; "
        "print(sorted(m for m in sys.modules if m == 'azure' or m.startswith('azure.')))"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "[]"
