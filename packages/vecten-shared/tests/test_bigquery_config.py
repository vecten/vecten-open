"""BigQuery's configuration, its connection and the credentials that reach it."""

import json
import os
import stat
from types import SimpleNamespace
from typing import cast

import pytest

from vecten_shared import google_clients
from vecten_shared.config import (
    BIGQUERY_GATE_VAR,
    BIGQUERY_INCOMPLETE,
    OFFERED_WAREHOUSES,
    load_config,
    parse_warehouse_locator,
)
from vecten_shared.declarations import secret_problem
from vecten_shared.output import ExitCode, Failure
from vecten_shared.provider import ConnectionSpec, Provider, SecretNotSet, scope_for
from vecten_shared.provider.local import LocalProvider
from vecten_shared.provider.runtime import OutputsRuntimeProvider

TOML = """users = 5
[project]
name = "acme"
scaffold_version = "0.3.0"
[warehouse]
kind = "bigquery"
"""


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv(BIGQUERY_GATE_VAR, "1")


def write(root, extra=""):
    (root / "vecten.toml").write_text(TOML + extra)
    return root


def usage(url):
    with pytest.raises(Failure) as exc:
        parse_warehouse_locator(url)
    assert exc.value.code == ExitCode.USAGE
    return exc.value.message


@pytest.mark.parametrize("value", [None, "", "0", "true"])
def test_bigquery_is_refused_until_the_build_opts_in(tmp_path, monkeypatch, value):
    monkeypatch.delenv(BIGQUERY_GATE_VAR, raising=False)
    if value is not None:
        monkeypatch.setenv(BIGQUERY_GATE_VAR, value)
    with pytest.raises(Failure) as exc:
        load_config(write(tmp_path))
    assert exc.value.code == ExitCode.CONFIG and BIGQUERY_INCOMPLETE in exc.value.message
    assert usage("bigquery://acme-data?location=EU") == BIGQUERY_INCOMPLETE


def test_bigquery_is_not_offered():
    assert OFFERED_WAREHOUSES == ("postgres", "snowflake")


def test_the_warehouse_section_holds_the_project_and_location(tmp_path, enabled):
    root = write(tmp_path, 'project = "acme-data"\nlocation = "EU"\n')
    warehouse = load_config(root).warehouse
    assert (warehouse.project, warehouse.location) == ("acme-data", "EU")


@pytest.mark.parametrize(
    ("line", "named"),
    [('project = "Acme Data"', "'Acme Data'"), ('location = "e u"', "'e u'")],
)
def test_a_malformed_project_or_location_is_refused(tmp_path, enabled, line, named):
    with pytest.raises(Failure) as exc:
        load_config(write(tmp_path, line + "\n"))
    assert exc.value.code == ExitCode.CONFIG and named in exc.value.message


@pytest.mark.parametrize("project", ["acme-data", "example.com:acme-data"])
def test_the_locator_names_the_project_and_location(enabled, project):
    section = parse_warehouse_locator(f"bigquery://{project}?location=europe-west3")
    assert section.kind == "bigquery" and section.existing
    assert (section.project, section.location) == (project, "europe-west3")


@pytest.mark.parametrize(
    ("url", "named"),
    [
        ("bigquery://acme-data", "location"),
        ("bigquery://acme-data?location=", "location"),
        ("bigquery://?location=EU", "needs a project"),
        ("bigquery://Acme_Data?location=EU", "'Acme_Data'"),
        ("bigquery://acme-data?location=e%20u", "'e u'"),
    ],
)
def test_an_incomplete_locator_names_what_is_wrong(enabled, url, named):
    assert named in usage(url)


@pytest.mark.parametrize("job_project", [None, "acme-billing"])
def test_a_host_connects_to_the_project_ship_wrote(tmp_path, enabled, monkeypatch, job_project):
    root = write(tmp_path, 'project = "acme-prod"\nlocation = "US"\n')
    monkeypatch.setenv("VECTEN_BIGQUERY_PROJECT", "acme-staging")
    monkeypatch.setenv("VECTEN_BIGQUERY_LOCATION", "EU")
    monkeypatch.delenv("VECTEN_BIGQUERY_JOB_PROJECT", raising=False)
    if job_project:
        monkeypatch.setenv("VECTEN_BIGQUERY_JOB_PROJECT", job_project)
    assert OutputsRuntimeProvider(root, "staging").connection(
        "staging", "warehouse"
    ) == ConnectionSpec(
        kind="bigquery",
        database="acme-staging",
        role="",
        auth="google",
        location="EU",
        job_project=job_project or "acme-staging",
    )


@pytest.mark.parametrize("missing", ["VECTEN_BIGQUERY_PROJECT", "VECTEN_BIGQUERY_LOCATION"])
def test_a_host_never_falls_back_to_the_project_in_vecten_toml(
    tmp_path, enabled, monkeypatch, missing
):
    root = write(tmp_path, 'project = "acme-prod"\nlocation = "US"\n')
    monkeypatch.setenv("VECTEN_BIGQUERY_PROJECT", "acme-staging")
    monkeypatch.setenv("VECTEN_BIGQUERY_LOCATION", "EU")
    monkeypatch.delenv(missing)
    with pytest.raises(Failure) as exc:
        OutputsRuntimeProvider(root, "staging").connection("staging", "warehouse")
    assert exc.value.code == ExitCode.PREREQUISITE and missing in exc.value.message


@pytest.mark.parametrize(
    ("name", "scope"),
    [
        ("GOOGLE_CREDENTIALS_JSON", "platform"),
        ("MCP_GOOGLE_CREDENTIALS_JSON", "mcp"),
        ("DEPLOY_GOOGLE_CREDENTIALS", "deploy"),
    ],
)
def test_no_extension_may_declare_a_google_credential(name, scope):
    assert scope_for(name) == scope
    assert secret_problem(name)


def store(secrets, failure=None):
    def get_secret(name):
        if name not in secrets:
            raise failure or SecretNotSet(f"secret {name} is not set")
        return secrets[name]

    # No list_secrets: a Google Cloud host may not list its secrets.
    return cast(Provider, SimpleNamespace(get_secret=get_secret))


@pytest.mark.parametrize(
    ("component", "expected"), [("platform", "loader configuration"), ("mcp", "mcp configuration")]
)
def test_each_component_uses_its_own_stored_credential(monkeypatch, component, expected):
    monkeypatch.setattr(google_clients, "credentials", lambda info=None: info)
    provider = store(
        {
            "GOOGLE_CREDENTIALS_JSON": "loader configuration",
            "MCP_GOOGLE_CREDENTIALS_JSON": "mcp configuration",
        }
    )
    assert google_clients.warehouse_credentials(provider, component) == expected
    with google_clients.warehouse_credentials_file(provider, component) as path:
        assert path is not None and path.read_text() == expected
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert not path.exists()


def test_without_a_stored_credential_the_hosts_own_identity_signs(monkeypatch):
    monkeypatch.setattr(google_clients, "credentials", lambda info=None: ("asked for", info))
    provider = store({"GOOGLE_CREDENTIALS_JSON": "loader configuration"})
    assert google_clients.warehouse_credentials(provider, "mcp") == ("asked for", None)
    with google_clients.warehouse_credentials_file(provider, "mcp") as path:
        assert path is None


# PREREQUISITE is also the code of a value that is not text and of a missing outputs file.
@pytest.mark.parametrize("code", [ExitCode.TOOL_FAILED, ExitCode.PREREQUISITE])
def test_a_credential_that_cannot_be_read_is_not_an_absent_one(code):
    provider = store({}, Failure(code, "cannot be read"))
    with pytest.raises(Failure) as exc:
        google_clients.warehouse_credentials(provider, "platform")
    assert exc.value.code == code
    with (
        pytest.raises(Failure) as exc,
        google_clients.warehouse_credentials_file(provider, "platform"),
    ):
        pass
    assert exc.value.code == code


def test_an_unusable_stored_credential_is_never_quoted():
    provider = store({"GOOGLE_CREDENTIALS_JSON": json.dumps({"type": "s3cr3t"})})
    with pytest.raises(Failure) as exc:
        google_clients.warehouse_credentials(provider, "platform")
    assert exc.value.code == ExitCode.CONFIG and "s3cr3t" not in exc.value.message


def test_an_empty_stored_credential_is_not_an_absent_one(tmp_path):
    (tmp_path / ".env").write_text("GOOGLE_CREDENTIALS_JSON=\n")
    provider = LocalProvider(tmp_path, inside_compose=False)
    with pytest.raises(Failure, match="is empty"):
        google_clients.warehouse_credentials(provider, "platform")
