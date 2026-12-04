"""Use the production driver settings against a PostgreSQL server with a private test CA."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tarfile
from dataclasses import replace
from pathlib import Path

import certifi
import psycopg
import psycopg2
import pytest
import yaml
from dlt.destinations.impl.postgres.configuration import PostgresCredentials
from sqlalchemy import create_engine, text

from vecten.deploy import bundle
from vecten.deploy.vm import apply
from vecten_mcp.runtime_setup import postgres_options, state_url
from vecten_platform.dbt.profile import profile_env
from vecten_platform.dbt.runner import base_env, run_dbt
from vecten_platform.sync.destination import build_destination
from vecten_shared.config import load_config
from vecten_shared.provider import ConnectionSpec, PostgresTLS
from vecten_shared.provider.environment import EnvironmentOutputs

from .deploy_fixtures import COMMIT, minimal_outputs, render_aws
from .docker_util import docker_available, pg_container

pytestmark = [pytest.mark.docker, pytest.mark.xdist_group("postgres-tls")]


# Some libpq builds lose OpenSSL's error text after a failed certificate handshake.
TLS_REFUSAL = r"certificate verify failed|SSL error: no SSL error reported"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    if not docker_available():
        pytest.skip("Docker unavailable")
    root = tmp_path_factory.mktemp("postgres-tls")
    project = render_aws(root / "project")
    init = root / "init"
    init.mkdir()
    script = init / "tls.sh"
    script.write_text(
        """#!/bin/sh
set -eu
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost \\
  -addext subjectAltName=DNS:localhost -keyout "$PGDATA/server.key" -out "$PGDATA/server.crt"
chmod 600 "$PGDATA/server.key"
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -c 'ALTER SYSTEM SET ssl = on'
"""
    )
    script.chmod(0o755)
    with pg_container(init, {"POSTGRES_USER": "mcp_state", "POSTGRES_PASSWORD": "fixture"}) as (
        connect,
        name,
    ):
        with connect("mcp_state", "fixture", "postgres") as connection:
            port = connection.info.port
        ca = root / "trusted.pem"
        subprocess.run(
            ["docker", "cp", f"{name}:/var/lib/postgresql/data/server.crt", str(ca)], check=True
        )
        yield (
            project,
            name,
            ConnectionSpec(
                kind="postgres",
                database="postgres",
                role="mcp_state",
                auth="password",
                host="localhost",
                port=port,
                tls=PostgresTLS("verify-full", str(ca)),
            ),
        )


@pytest.mark.parametrize("trusted", [True, False], ids=["trusted", "untrusted"])
def test_clients_verify_postgres(server, trusted, monkeypatch):
    monkeypatch.setenv("PGHOSTADDR", "127.0.0.1")
    project, _, spec = server
    if not trusted:
        spec = replace(spec, tls=PostgresTLS("verify-full", certifi.where()))
    credentials = PostgresCredentials(
        build_destination(spec, "fixture").config_params["credentials"]
    )
    engine = create_engine(state_url(spec, "fixture", "aws"))
    try:
        if trusted:
            with engine.connect() as state:
                assert state.execute(text("select 1")).scalar() == 1
        else:
            from sqlalchemy.exc import OperationalError

            with pytest.raises(OperationalError, match=TLS_REFUSAL):
                engine.connect()
    finally:
        engine.dispose()

    def warehouse():
        return psycopg.connect(
            host=spec.host,
            port=spec.port,
            user=spec.role,
            password="fixture",
            dbname=spec.database,
            **postgres_options(spec, "aws"),
        )

    def loader():
        return psycopg2.connect(credentials.to_native_representation())

    for connect in (warehouse, loader):
        if trusted:
            conn = connect()
            try:
                with conn.cursor() as cur:
                    cur.execute("select 1")
                    assert cur.fetchone() == (1,)
            finally:
                conn.close()
        else:
            with pytest.raises(
                (psycopg.OperationalError, psycopg2.OperationalError),
                match=TLS_REFUSAL,
            ):
                connect()

    dbt = project / "dbt"
    result = run_dbt(
        ["debug", "--connection"], project_dir=dbt, env=base_env(dbt, profile_env(spec, "fixture"))
    )
    if trusted:
        assert result.returncode == 0, result.stdout
    else:
        assert result.returncode != 0
        assert re.search(TLS_REFUSAL, result.stdout + result.stderr)


class FixtureSecrets(apply.Backend):
    def read_reference(self, reference):
        return '{"username":"mcp_state","password":"fixture"}'

    def read_secret(self, name):
        return "fixture"


def test_shipped_setup_and_airflow_use_the_mounted_ca(server, tmp_path, monkeypatch):
    project, container, spec = server
    assert spec.tls
    monkeypatch.setattr(bundle, "RDS_ROOTS", Path(spec.tls.sslrootcert))
    outputs = minimal_outputs()
    outputs["postgres"]["state"].update(host="localhost", databases=["airflow"])
    archive = bundle.build_host_bundle(
        project,
        load_config(project),
        "prod",
        EnvironmentOutputs.model_validate(outputs),
        "main",
        COMMIT,
        tmp_path,
        metadata=({}, {}),
    )
    release = tmp_path / "release"
    with tarfile.open(archive) as tar:
        tar.extractall(release, filter="data")
    host = apply.load_host(release)

    backend = FixtureSecrets()
    network = f"container:{container}"

    def run_setup(args, *, env):
        # The test server listens on localhost in its own network namespace.
        args[args.index("--network") + 1] = network
        result = subprocess.run(args, env=os.environ | env, capture_output=True, text=True)
        if result.returncode:
            assert "certificate verify failed" in result.stderr, result.stderr
        return result

    apply.run_setup(host, outputs, run_setup, backend)
    airflow_url = apply.secret_env(host, outputs, run_setup, backend)["AIRFLOW_DATABASE_URL"]
    stack = release / ".vecten" / "stack"
    compose = yaml.safe_load((stack / "docker-compose.yml").read_text())
    mount = next(
        v for v in compose["services"]["airflow-scheduler"]["volumes"] if "postgres-ca" in v
    )
    source, target, mode = mount.split(":")
    assert mode == "ro"
    args = [
        "docker",
        "run",
        "--rm",
        "--network",
        network,
        "-v",
        f"{(stack / source).resolve()}:{target}:{mode}",
        host["postgres_image"],
        "psql",
        airflow_url.replace("postgresql+psycopg2:", "postgresql:"),
        "-Atc",
        "select 1",
    ]
    assert subprocess.run(args, capture_output=True, text=True, check=True).stdout.strip() == "1"
    (release / ".vecten/ship/postgres-ca/state.pem").write_bytes(Path(certifi.where()).read_bytes())
    with pytest.raises(apply.AgentError, match="setup SQL"):
        apply.run_setup(host, outputs, run_setup, backend)
    refused = subprocess.run(args, capture_output=True, text=True)
    assert refused.returncode != 0 and "certificate verify failed" in refused.stderr


def test_azure_dumps_verify_the_server_using_the_current_release(server, tmp_path, monkeypatch):
    _, container, spec = server
    assert spec.tls
    project = render_aws(tmp_path / "azure", cloud="azure")
    outputs = minimal_outputs()
    outputs["postgres"]["state"].update(host="localhost", databases=["mcp_state"])
    monkeypatch.setattr(bundle.certifi, "where", lambda: spec.tls.sslrootcert)
    archive = bundle.build_host_bundle(
        project,
        load_config(project),
        "prod",
        EnvironmentOutputs.model_validate(outputs),
        "main",
        COMMIT,
        tmp_path,
        metadata=({}, {}),
    )
    release = tmp_path / COMMIT
    with tarfile.open(archive) as tar:
        tar.extractall(release, filter="data")
    (tmp_path / "current").symlink_to(release)
    monkeypatch.setattr(apply, "backend_for", lambda *_: FixtureSecrets())
    sent = []

    def upload(method, url, headers, body):
        sent.append((url, body))
        return 201, b""

    monkeypatch.setattr(apply, "_module_http", upload)
    popen = subprocess.Popen

    def on_database_network(args, **kwargs):
        # The client's localhost is the server container on both Linux and Docker Desktop.
        args[args.index("--network") + 1] = f"container:{container}"
        return popen(args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", on_database_network)
    names = ("state-mcp_state.dump", "state-roles.sql")
    urls = {name: f"https://backup.test/backups/{name}?sig=test" for name in names}
    monkeypatch.setenv("VECTEN_DUMP_URLS", json.dumps(urls))
    apply.dump_current(tmp_path, subprocess.run)
    for name, signature in zip(names, (b"PGDMP", b"CREATE ROLE"), strict=True):
        assert any(name in url and signature in body for url, body in sent)
        assert any(name in url and "comp=blocklist" in url for url, _ in sent)

    (release / apply.SHIP_DIR / "postgres-ca/state.pem").write_bytes(bundle.RDS_ROOTS.read_bytes())
    for name in names:
        sent.clear()
        monkeypatch.setenv("VECTEN_DUMP_URLS", json.dumps({name: urls[name]}))
        with pytest.raises(apply.AgentError, match="pg_dump.*failed"):
            apply.dump_current(tmp_path, subprocess.run)
        assert not any("comp=blocklist" in url for url, _ in sent)
